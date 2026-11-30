"""Boot state through the real host (#129), on an authored card; no card bytes.

The authored card writes a spin loop into RAM bank $80, maps it and jumps
there: the "IPL handoff". One run captures the boot state at that jump, one
starts from it on the card's data, and one simply runs the card. The last two
must end in the same CPU state at the same tick.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from pcerecomp import card_data

ROOT = Path(__file__).resolve().parents[1]
EXE = '.exe' if os.name == 'nt' else ''
HEADLESS = Path(os.environ.get('PCE_TEST_HEADLESS', ROOT/'build'/('pce-headless'+EXE)))
TICKS = '400000'


def authored_card():
    card = bytearray(262144)
    program = bytes([0x78,                    # SEI
                     0xA9, 0x80, 0x53, 0x04,  # LDA #$80; TAM #$04: RAM bank $80 at $4000
                     0xA9, 0x80, 0x8D, 0x00, 0x40, 0xA9, 0xFE, 0x8D, 0x01, 0x40,  # $4000: BRA $4000
                     0x4C, 0x00, 0x40])       # JMP $4000: the handoff
    card[:len(program)] = program
    card[0x1FFE:0x2000] = b'\x00\xE0'         # Reset vector $E000 (bank 0)
    return bytes(card)


@unittest.skipUnless(HEADLESS.is_file(), 'pce-headless is not built')
class BootStateHostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.card = self.root/'card.pce'
        self.card.write_bytes(authored_card())
        self.data = self.root/'card-data.bin'
        self.data.write_bytes(card_data.card_data_bytes(
            authored_card(), verified={'super-3.0': hashlib.sha256(authored_card()).hexdigest()}))

    def run_host(self, *argv):
        result = subprocess.run([str(HEADLESS), *argv, '--firmware-services', 'ex_getver'],
                                capture_output=True, text=True, timeout=120)
        return result.returncode, (json.loads(result.stdout) if result.stdout.strip() else None), result.stderr

    def test_a_captured_boot_state_continues_on_card_data_like_the_card(self):
        boot = self.root/'boot.pceboot'
        code, report, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid',
                                          '--boot-state-out', str(boot))
        self.assertEqual(code, 0, err)
        self.assertEqual((report['stop'], report['pc'], report['mpr'][2]), ('boot_state', 0x4000, 0x80))
        self.assertNotIn(authored_card()[:18], boot.read_bytes())  # No card bytes in the file.
        code, from_state, err = self.run_host('--card-data-boot', str(boot), str(self.data), '1000000', TICKS, 'hybrid')
        self.assertEqual(code, 0, err)
        code, from_card, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid')
        self.assertEqual(code, 0, err)
        for key in ('pc', 'a', 'x', 'y', 'sp', 'p', 'mpr', 'ticks', 'cycles', 'clock_divisor'):
            self.assertEqual(from_state[key], from_card[key], key)
        self.assertEqual(from_state['boot']['mode'], 'card-data-boot')

    def test_a_loaded_save_replaces_the_boot_states_bram(self):
        boot = self.root/'boot.pceboot'
        code, _, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid',
                                     '--boot-state-out', str(boot))
        self.assertEqual(code, 0, err)
        save = self.root/'save.bin'
        save.write_bytes(b'HUBM\x00\x88\x10\x80' + bytes(range(256))*7 + bytes(248))
        out = self.root/'out.bin'
        code, report, err = self.run_host('--card-data-boot', str(boot), str(self.data), '1000000', TICKS, 'hybrid',
                                          '--bram', str(save), '--bram-out', str(out))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.read_bytes(), save.read_bytes())  # Not the blank BRAM captured at handoff.
        code, _, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid',
                                     '--bram', str(save), '--boot-state-out', str(self.root/'with-save.pceboot'))
        self.assertNotEqual(code, 0); self.assertIn('must not carry a save', err)
        self.assertFalse((self.root/'with-save.pceboot').exists())

    def test_a_card_data_boot_with_audio_output_restores_like_the_card(self):
        # #140: the restore validates audio configuration against the capture,
        # so audio output must be configured before it, as on the capture run.
        audio = ['--audio-output', 'on', '--audio-profile', 'raw', '--audio-rate', '44100', '--audio-timing', 'gear']
        boot = self.root/'audio.pceboot'
        code, _, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid',
                                     '--boot-state-out', str(boot), *audio)
        self.assertEqual(code, 0, err)
        code, from_state, err = self.run_host('--card-data-boot', str(boot), str(self.data), '1000000', TICKS, 'hybrid', *audio)
        self.assertEqual(code, 0, err)
        code, from_card, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid', *audio)
        self.assertEqual(code, 0, err)
        for key in ('pc', 'a', 'x', 'y', 'sp', 'p', 'mpr', 'ticks', 'cycles'):
            self.assertEqual(from_state[key], from_card[key], key)
        self.assertEqual(from_state['audio_output'], from_card['audio_output'])

    def test_a_boot_state_is_refused_with_other_card_data_or_a_damaged_file(self):
        boot = self.root/'boot.pceboot'
        self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid', '--boot-state-out', str(boot))
        other = self.root/'other.bin'
        other.write_bytes(bytes(card_data.CARD_DATA_SIZE))
        code, _, err = self.run_host('--card-data-boot', str(boot), str(other), '1000000', TICKS, 'hybrid')
        self.assertNotEqual(code, 0); self.assertIn("card data is not the one this boot state's BIOS gives", err)
        damaged = bytearray(boot.read_bytes()); damaged[20] ^= 0xFF
        (self.root/'damaged.pceboot').write_bytes(damaged)
        code, _, err = self.run_host('--card-data-boot', str(self.root/'damaged.pceboot'), str(self.data), '1000000', TICKS, 'hybrid')
        self.assertNotEqual(code, 0); self.assertIn('damaged', err)
        code, _, err = self.run_host('--system-card-reset', 'super', str(self.card), '1000000', TICKS, 'hybrid',
                                     '--boot-state-out', str(boot))  # Exists: refused.
        self.assertNotEqual(code, 0); self.assertIn('already exists', err)


if __name__ == '__main__':
    unittest.main()
