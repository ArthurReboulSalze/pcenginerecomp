"""Authored advisory atlas lineage, coordinates and fail-closed interchange."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp import coverage_atlas as atlas,history
from tests.test_history import capture,row,MPR


class CoverageAtlasTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'authored.bin';self.source.write_bytes(bytes.fromhex('A9 2A A2 07'))
        self.input=self.write('capture.json',capture([row(native=2,interpreted=3)],abi=29))

    def write(self,name,value):
        path=self.root/name;path.write_text(json.dumps(value),encoding='utf-8');return path

    def test_default_does_not_guess_rom_or_ram_file_mapping(self):
        value=atlas.export_atlas(self.source,capture_path=self.input)
        self.assertEqual(value['ranges'],[])
        self.assertIsNone(value['identities'][0]['source_offsets'])
        self.assertEqual(value['identities'][0]['mpr'],MPR)
        self.assertEqual(value['identities'][0]['physical'],[0x100000,0x100001])
        self.assertFalse(value['execution_evidence']);self.assertTrue(value['advisory'])
        self.assertNotIn('runtime_abi',value)
        self.assertNotIn('checkpoint_origin',value)
        self.assertEqual(value['inputs'][0]['metadata']['runtime_abi'],29)

    def test_explicit_projection_checks_every_byte_and_keeps_unmapped(self):
        value=atlas.export_atlas(self.source,capture_path=self.input,physical_base=0x100000)
        self.assertEqual(value['identities'][0]['source_offsets'],[0,1])
        self.assertEqual(value['ranges'],[dict(start=0,length=2,nature=['code-observed'],
            evidence=['caller-linear-projection','capture-historical'],
            counts=dict(historical_native_hits=2,historical_interpreted_hits=3))])
        self.assertEqual(atlas.validate_atlas(value,self.source),value)
        wrong=atlas.export_atlas(self.source,capture_path=self.input,physical_base=0x100001)
        self.assertIsNone(wrong['identities'][0]['source_offsets'])
        self.assertEqual(wrong['extensions']['projection']['unmapped_identities'],1)

    def test_mixed_history_preserves_abi_origin_and_selected_contributions(self):
        origin=dict(sha256='a'*64,ticks=8,frame=2,native_steps=7,interpreter_steps=1)
        first=self.write('first.json',capture([row(native=2,interpreted=3)],abi=18))
        second=self.write('second.json',capture([row(native=11),row(0x4002,(0xA2,7),native=4)],abi=29,origin=origin))
        old=history.compose_history([first],self.root/'old')
        new=history.compose_history([second],self.root/'new',baseline_history=old.index_path,history_version=3)
        value=atlas.export_atlas(self.source,history_path=new.index_path,physical_base=0x100000)
        inputs=[item for item in value['inputs'] if item['kind']=='capture']
        self.assertEqual({item['metadata']['runtime_abi'] for item in inputs},{18,29})
        self.assertEqual(next(item['metadata']['checkpoint_origin'] for item in inputs if item['metadata']['runtime_abi']==29),origin)
        self.assertEqual(value['identities'][0]['native_hits'],2)
        self.assertEqual(value['identities'][0]['interpreted_hits'],3)
        self.assertEqual(value['identities'][1]['native_hits'],4)
        index=next(item for item in value['inputs'] if item['kind']=='history-index')
        self.assertEqual(index['metadata']['schema'],3)
        self.assertEqual(index['metadata']['accounting']['historical_totals']['native_hits'],17)
        self.assertEqual(index['metadata']['accounting']['selected_historical_totals']['native_hits'],6)
        for identity in value['identities']:
            self.assertEqual(sum(row['native_hits'] for row in identity['contributions']),identity['native_hits'])
        self.assertFalse(value['execution_evidence'])

    def test_distinct_full_mpr_contexts_are_not_collapsed(self):
        other=list(MPR);other[6]=133
        path=self.write('contexts.json',capture([row(native=2),row(mpr=other,native=4)],abi=29))
        value=atlas.export_atlas(self.source,capture_path=path,physical_base=0x100000)
        self.assertEqual(len(value['identities']),2)
        self.assertEqual(value['ranges'][0]['counts']['historical_native_hits'],6)

    def test_canonical_roundtrip_refuses_overwrite_and_noncanonical(self):
        value=atlas.export_atlas(self.source,capture_path=self.input)
        path=self.root/'atlas.json';atlas.write_atlas(value,path)
        self.assertEqual(path.read_bytes(),atlas.canonical_bytes(value))
        self.assertEqual(atlas.load_atlas(path,self.source),value)
        with self.assertRaises(FileExistsError):atlas.write_atlas(value,path)
        path.write_bytes(json.dumps(value,indent=2).encode())
        with self.assertRaisesRegex(ValueError,'canonical'):atlas.load_atlas(path)
        path.write_bytes(b'{"schema":1,"schema":1}')
        with self.assertRaises(ValueError):atlas.load_atlas(path)

    def test_source_binding_and_instruction_witnesses_fail_closed(self):
        value=atlas.export_atlas(self.source,capture_path=self.input,physical_base=0x100000)
        self.source.write_bytes(bytes.fromhex('A9 2B A2 07'))
        with self.assertRaisesRegex(ValueError,'SHA256'):atlas.validate_atlas(value,self.source)
        wrong=self.root/'other.bin';wrong.write_bytes(bytes.fromhex('A9 2B A2 07'))
        changed=copy.deepcopy(value);changed['source'],_=atlas._source(wrong)
        with self.assertRaisesRegex(ValueError,'witness'):atlas.validate_atlas(changed,wrong)

    def test_structural_negative_cases(self):
        original=atlas.export_atlas(self.source,capture_path=self.input,physical_base=0x100000)
        variants=[]
        def add(change):
            value=copy.deepcopy(original);change(value);variants.append(value)
        add(lambda v:v.update(execution_evidence=True))
        add(lambda v:v['source'].update(size_bytes=True))
        add(lambda v:v['source'].update(sha256='A'*64))
        add(lambda v:v['identities'][0].update(mpr=[0]*7))
        add(lambda v:v['identities'][0].update(physical=[0,1]))
        add(lambda v:v['identities'][0].update(data=[0xA9]))
        add(lambda v:v['identities'][0].update(source_offsets=[0]))
        add(lambda v:v['identities'][0].update(native_hits=3))
        add(lambda v:v['identities'][0].update(input_sha256s=['b'*64]))
        add(lambda v:v['ranges'].append(copy.deepcopy(v['ranges'][0])))
        add(lambda v:v['ranges'][0].update(length=5))
        add(lambda v:v['ranges'][0].update(evidence=['z','a']))
        add(lambda v:v['ranges'][0]['counts'].update(bad=-1))
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):atlas.validate_atlas(value)

    def test_empty_source_only_and_mutually_exclusive_observations(self):
        value=atlas.export_atlas(self.source)
        self.assertEqual(value['inputs'],[]);self.assertEqual(value['identities'],[])
        with self.assertRaises(ValueError):atlas.export_atlas(self.source,capture_path=self.input,history_path=self.root)
        with self.assertRaises(ValueError):atlas.export_atlas(self.source,physical_base=True)


if __name__=='__main__':unittest.main()
