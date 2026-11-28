"""Authored stack-clobber expectations through the existing CPU vector adapter.

These are not imported corpus vectors or an independent emulator execution.
Literal restored-register expectations follow Geargrafx's pinned stack save /
restore ordering, while this optional probe executes our interpreter. Existing
block_tests.cpp separately covers both tiers with an independent byte model.
"""
import copy
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

PROBE = os.environ.get('PCE_TEST_HUC6280_PROBE')
MPR = [255, 248, 1, 2, 3, 4, 5, 0]
REGISTERS = dict(a=0x24, x=0x68, y=0x93)
MODES = {0x73: (0x4000, 0x2000), 0xC3: (0x5FFF, 0x3FFF),
         0xF3: (0x4000, 0x2000), 0xE3: (0x4000, 0x2100),
         0xD3: (0x4000, 0x2100)}
LENGTH = 8192


def expected_registers(opcode, sp):
    # Entry pushes Y at SP, A at SP-1, X at SP-2. Exit restores those exact
    # three cells, with eight-bit wrap. The destination span is authored here,
    # not obtained from the analyzer or the runtime's block-address helper.
    saved = dict(y=0x100+sp, a=0x100+((sp-1)&255), x=0x100+((sp-2)&255))
    written = set(range(0x2000)) if opcode in (0x73, 0xC3, 0xF3) else (
        {0x100, 0x101} if opcode == 0xE3 else {0x100})
    return {name: 0 if address in written else REGISTERS[name]
            for name, address in saved.items()}, saved


def vector(opcode, sp, flags):
    source, destination = MODES[opcode]
    data = bytes([opcode])+b''.join(value.to_bytes(2, 'little')
                                  for value in (source, destination, LENGTH))
    restored, saved = expected_registers(opcode, sp)
    # Code is in bank 0, zero source data in untouched bank 1, destinations
    # in base WRAM. No source byte can come from the three temporary saves.
    code = [(index, byte) for index, byte in enumerate(data)]
    initial_ram = code+[(8192, 0)]+[(0x1F0000+address, 0x5A) for address in saved.values()]
    final_ram = code+[(0x1F0000+saved[name], restored[name]) for name in saved]
    return dict(name=f'authored-{opcode:02X}-SP{sp:02X}-P{flags:02X}', opcode=opcode,
        initial=dict(**REGISTERS, sp=sp, p=flags, pc=0xE000, ram=initial_ram),
        final=dict(**restored, sp=sp, p=flags & 0xDF, pc=0xE007, ram=final_ram))


def _state(value):
    result = struct.pack('<i5BH', 0, value['a'], value['x'], value['y'],
                         value['sp'], value['p'], value['pc'])+bytes(MPR)
    result += struct.pack('<i', len(value['ram']))
    return result+b''.join(struct.pack('<IB', address, byte) for address, byte in value['ram'])


def encode(vectors):
    result = bytearray(struct.pack('<I', len(vectors)))
    for value in vectors:
        result += struct.pack('<i', 0)+value['name'].encode('ascii').ljust(50, b'\0')
        result += struct.pack('<I', value['opcode'])+_state(value['initial'])+_state(value['final'])
        # Authored sparse expectations, not generator-truncated external data.
        # This adapter observes the complete CPU cycle total, not bus traces.
        result += struct.pack('<II', 17+6*LENGTH, 0)
    return bytes(result)


class StartupStackClearReferenceTests(unittest.TestCase):
    def test_literal_partial_restoration_and_wrap_cases(self):
        self.assertEqual(expected_registers(0xE3, 0)[0], dict(a=0x24, x=0x68, y=0))
        self.assertEqual(expected_registers(0xE3, 1)[0], dict(a=0, x=0x68, y=0))
        self.assertEqual(expected_registers(0xE3, 2)[0], dict(a=0, x=0, y=0x93))
        self.assertEqual(expected_registers(0xD3, 1)[0], dict(a=0, x=0x68, y=0x93))
        self.assertEqual(expected_registers(0xD3, 2)[0], dict(a=0x24, x=0, y=0x93))
        self.assertEqual(expected_registers(0xD3, 255)[0], REGISTERS)
        for opcode in (0x73, 0xC3, 0xF3):
            for sp in range(256):
                self.assertEqual(expected_registers(opcode, sp)[0], dict(a=0, x=0, y=0))

    def test_zero_restored_registers_do_not_recompute_nz(self):
        value = vector(0x73, 0, 0xA1)
        self.assertEqual([value['final'][name] for name in ('a', 'x', 'y')], [0, 0, 0])
        self.assertEqual(value['final']['p'], 0x81)  # N remains set, Z stays clear.
        self.assertEqual(value['initial']['sp'], value['final']['sp'])

    @unittest.skipUnless(PROBE, 'Set PCE_TEST_HUC6280_PROBE to the existing authored CPU probe')
    def test_all_sp_five_modes_literal_register_status_and_sparse_ram(self):
        with tempfile.TemporaryDirectory(prefix='pce-startup-clear-vectors-') as folder:
            directory = Path(folder)
            for opcode in MODES:
                vectors = [vector(opcode, sp, flags) for sp in range(256)
                           for flags in (0, 0xFF, 0xA1)]
                (directory/f'{opcode:02x}.json.bin').write_bytes(encode(vectors))
            result = subprocess.run([PROBE, 'interp', str(directory), '73,c3,d3,e3,f3'],
                capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(rows), 5)
            for row in rows:
                with self.subTest(opcode=row['opcode']):
                    self.assertEqual(row['vectors'], 768)
                    self.assertEqual(row['executed'], 768)
                    self.assertEqual(row['both_equal'], 768)
                    for name in ('refused', 'faulted', 'state_not_comparable', 'state_different', 'cycles_different'):
                        self.assertEqual(row[name], 0)
            wrong_registers = vector(0x73, 0xFF, 0xA1)
            wrong_registers['final'].update(REGISTERS)
            wrong_flags = copy.deepcopy(vector(0x73, 0, 0xA1))
            wrong_flags['final']['p'] = 0x03  # Wrongly recomputed N/Z from zero.
            (directory/'73.json.bin').write_bytes(encode([wrong_registers, wrong_flags]))
            negative = subprocess.run([PROBE, 'interp', str(directory), '73'],
                capture_output=True, text=True, timeout=20)
            self.assertEqual(negative.returncode, 0, negative.stderr)
            verdict = json.loads(negative.stdout)
            self.assertEqual(verdict['both_equal'], 0)
            self.assertEqual(verdict['state_different'], 2)
            self.assertEqual(verdict['classes']['registers'], 1)
            self.assertEqual(verdict['classes']['flags'], 1)
            self.assertEqual(verdict['cycles_different'], 0)


if __name__ == '__main__':
    unittest.main()
