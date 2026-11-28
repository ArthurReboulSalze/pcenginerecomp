"""Independent authored-byte checks; no guest/build or inferred execution claim."""
import importlib.util
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from pcerecomp.isa import decode

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('authored_input_branches',ROOT/'examples/input-branches/fixture.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)


class InputBranchesFixtureTests(unittest.TestCase):
    def test_boot_roots_have_exact_mapping_transitions_and_exclude_template(self):
        code,labels,rows=fixture.program()
        self.assertEqual(code[:14],bytes.fromhex('78 D8 D4 A2 FF 9A A9 FF 53 01 A9 F8 53 02'))
        expected=[0]*8;ends=[]
        for row in rows:
            self.assertEqual(row['mpr'],expected)
            start=row['offset'];pc=fixture.PC+start
            ins=decode(lambda address:code[address-fixture.PC],pc,row['mpr'])
            self.assertEqual(len(ins.data),row['length']);self.assertEqual(tuple(code[start:start+row['length']]),ins.data)
            ends.append(start+row['length'])
            if bytes(ins.data)==bytes.fromhex('53 01'):expected[0]=255
            if bytes(ins.data)==bytes.fromhex('53 02'):expected[1]=248
        self.assertEqual(expected,[255,248,0,0,0,0,0,0])
        self.assertEqual(max(ends),labels['ram_template']-fixture.PC)
        self.assertEqual(code[max(ends):],bytes.fromhex('A9 11 85 42 60'))
        self.assertNotIn(fixture.RAM_PC,{fixture.PC+row['offset'] for row in rows})

    def test_literal_input_latch_and_variant_routines_are_original_guest_operations(self):
        code,labels,rows=fixture.program()
        self.assertIn(bytes.fromhex('A9 03 8D 00 10 A9 00 8D 00 10 AD 00 10 29 01'),code)
        neutral=labels['neutral']-fixture.PC;pressed=labels['pressed']-fixture.PC
        self.assertEqual(code[neutral:pressed],bytes.fromhex('06 41 E6 43 A9 11 8D 01 22 20 00 22 60'))
        self.assertEqual(code[pressed:labels['ram_template']-fixture.PC],
                         bytes.fromhex('06 41 E6 41 E6 44 A9 22 8D 01 22 20 00 22 60'))
        template=labels['ram_template'].to_bytes(2,'little')
        self.assertIn(bytes([0x73])+template+bytes.fromhex('00 22 05 00'),code)
        self.assertIn(bytes.fromhex('AD 00 00 29 20'),code)
        self.assertIn(bytes.fromhex('E6 40 A5 40 C9 08'),code)
        self.assertIn(bytes.fromhex('A9 01 85 45'),code)
        targets=set(labels.values())
        for row in rows:
            offset=row['offset'];op=code[offset]
            if op in (0x80,0x90,0xF0):
                rel=code[offset+1];rel=rel-256 if rel>=128 else rel
                self.assertIn(fixture.PC+offset+2+rel,targets)
            if op==0x20:
                target=int.from_bytes(code[offset+1:offset+3],'little')
                self.assertTrue(target in targets or target==0x2200)

    def test_closed_form_path_expectations_are_literal_and_byte_bounded(self):
        self.assertEqual(fixture.expected([]),dict(phase=8,history=0,marker=17,neutral_hits=8,pressed_hits=0,ready=1))
        cases={(0,0):(10,0,17,10,0),(0,1):(10,1,34,9,1),
               (1,0):(10,2,17,9,1),(1,1):(10,3,34,8,2)}
        for bits,values in cases.items():
            expected=fixture.expected(bits)
            self.assertEqual(tuple(expected[k] for k in ('phase','history','marker','neutral_hits','pressed_hits')),values)
        self.assertEqual(fixture.expected([1],seed_phase=255,seed_history=255,seed_pressed_hits=255)['history'],255)
        self.assertEqual(fixture.expected([1],seed_phase=255,seed_history=255,seed_pressed_hits=255)['phase'],0)
        for bits in ([True],[2],'01'):
            with self.assertRaises(ValueError):fixture.expected(bits)

    def test_preparation_api_writes_authored_hucard_recipe_and_only_rom_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'fixture'
            with patch.object(fixture.prepare,'prepare_project') as prepare:
                result=fixture.prepare_fixture(out)
            prepare.assert_called_once_with(result['recipe'],out/'consumer')
            rom=result['image'].read_bytes();self.assertEqual(len(rom),8192)
            self.assertEqual(rom[-2:],bytes.fromhex('00 E0'))
            for offset in range(0x1FF6,0x2000,2):self.assertEqual(rom[offset:offset+2],bytes.fromhex('00 E0'))
            recipe=tomllib.loads(result['recipe'].read_text());self.assertEqual(recipe['boot']['mode'],'hucard-reset')
            self.assertEqual(recipe['runtime']['tier'],'hybrid');self.assertEqual(recipe['runtime']['joypad'],2)
            roots=json.loads((out/'roots.json').read_text())
            self.assertFalse(roots['execution_evidence']);self.assertEqual(len(roots['roots']),result['declared_instructions'])
            self.assertTrue(all(row['pc']>=0xE000 and 'rom_offsets' in row for row in roots['roots']))
            self.assertEqual(result['ram_pc'],0x2200);self.assertEqual(result['ram_physical'],0x1F0200)
            self.assertEqual(result['offsets']['marker'],0x42)
            with self.assertRaises(FileExistsError):fixture.prepare_fixture(out)


if __name__=='__main__':unittest.main()
