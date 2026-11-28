"""Authored loader-proven static mappings without fabricated retirements."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp import coverage_atlas as atlas,coverage_static as static,coverage_composition as composition,discovery


class CoverageStaticTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.image=self.root/'authored.pce';self.roots=self.root/'roots.json'

    def hucard(self,*,header='none',encoding='linear',profile='base',selector=0):
        size=0x280000 if profile=='sf2' else 8192
        decoded=bytearray([0xEA])*size
        offset=0x80000+(selector%4)*0x80000 if profile=='sf2' else 0
        decoded[offset:offset+2]=b'\xA9\x2A'
        reverse=bytes(int(f'{i:08b}'[::-1],2) for i in range(256))
        raw=bytes(decoded).translate(reverse) if encoding=='bit-reversed' else bytes(decoded)
        if header=='copier512':raw=b'H'*512+raw
        self.image.write_bytes(raw)
        mpr=[0]*8;pc=0x4000 if profile=='sf2' else 0xE000
        if profile=='sf2':mpr[2]=64
        doc=dict(format='pce-declared-roots-1',schema=1,kind='declared',execution_evidence=False,
            image=dict(sha256=hashlib.sha256(raw).hexdigest(),profile=profile,header=header,encoding=encoding),
            roots=[dict(pc=pc,mpr=mpr,selector=selector,rom_offsets=[offset,offset+1])])
        self.roots.write_text(json.dumps(doc,indent=2)+'\n');return doc

    def test_plain_and_headered_raw_offsets_preserve_original_bytes(self):
        for header,expected in (('none',[0,1]),('copier512',[512,513])):
            with self.subTest(header=header):
                self.hucard(header=header)
                value=static.export_static_atlas(self.image,declarations_path=self.roots)
                self.assertEqual(value['identities'],[])
                witness=value['extensions']['static']['identities'][0]
                self.assertEqual(witness['source_offsets'],expected)
                self.assertEqual(witness['data'],[0xA9,0x2A])
                self.assertEqual(value['ranges'][0]['start'],expected[0])
                self.assertEqual(value['ranges'][0]['counts'],{})
                self.assertFalse(value['execution_evidence'])
                self.assertNotIn('native_hits',witness)
                document=value['extensions']['static']['documents'][0]
                self.assertEqual(base64.b64decode(document['raw_base64']),self.roots.read_bytes())
                self.assertEqual(atlas.validate_atlas(value,self.image),value)

    def test_bit_reversed_header_witness_is_raw_not_decoded_source(self):
        self.hucard(header='copier512',encoding='bit-reversed')
        value=static.export_static_atlas(self.image,declarations_path=self.roots)
        witness=value['extensions']['static']['identities'][0]
        self.assertEqual(witness['data'],[0xA9,0x2A]);self.assertEqual(witness['raw_data'],[0x95,0x54])
        self.assertEqual(witness['source_offsets'],[512,513])
        self.assertEqual(atlas.validate_atlas(value,self.image),value)

    def test_sf2_selector_proves_different_raw_file_bank(self):
        self.hucard(profile='sf2',selector=3)
        value=static.export_static_atlas(self.image,declarations_path=self.roots)
        witness=value['extensions']['static']['identities'][0]
        self.assertEqual(witness['physical'],[0x80000,0x80001])
        self.assertEqual(witness['source_offsets'],[0x200000,0x200001])
        self.assertEqual(witness['selector'],3)

    def test_boot_payload_uses_loader_offsets_and_no_guessed_physical_base(self):
        self.image.write_bytes(b'\xA9\x2A');mpr=[255,248,128,129,130,131,132,0]
        doc=dict(format='pce-declared-boot-roots-1',schema=1,kind='declared',execution_evidence=False,
            image=dict(kind='payload',sha256=hashlib.sha256(self.image.read_bytes()).hexdigest(),physical_load=0x100000),
            roots=[dict(pc=0x4000,mpr=mpr,selector=0,source_offsets=[0,1])])
        self.roots.write_text(json.dumps(doc))
        value=static.export_static_atlas(self.image,declarations_path=self.roots)
        witness=value['extensions']['static']['identities'][0]
        self.assertEqual(witness['physical'],[0x100000,0x100001]);self.assertEqual(witness['source_offsets'],[0,1])

    def test_discovery_replays_full_original_numeric_graph(self):
        self.hucard();rom=bytearray(self.image.read_bytes());rom[:4]=b'\xA9\x2A\x80\xFC';self.image.write_bytes(rom)
        doc=json.loads(self.roots.read_text());doc['image']['sha256']=hashlib.sha256(rom).hexdigest();self.roots.write_text(json.dumps(doc))
        found=discovery.discover_roots(self.roots,self.image,self.root/'discovery',rom_ranges=[(0,4)])
        value=static.export_static_atlas(self.image,discovery_path=found.report_path)
        extension=value['extensions']['static']
        self.assertEqual(extension['kind'],'static_candidates')
        self.assertEqual({row['name'] for row in extension['documents']},{'discovery.json','roots.json','seed-roots.json'})
        self.assertEqual(len(extension['identities']),2)
        self.assertEqual(extension['policy']['static_reachability'],'candidates_only')
        self.assertEqual(atlas.validate_atlas(value,self.image),value)

    def test_static_composition_keeps_hit_free_witnesses_in_original_layer(self):
        self.hucard();value=static.export_static_atlas(self.image,declarations_path=self.roots)
        combined=composition.compose_atlases([value],source_path=self.image)
        self.assertEqual(combined['identities'],[])
        retained=combined['extensions']['composition']['layers'][0]['document']
        self.assertEqual(retained,value)
        self.assertEqual(combined['ranges'][0]['nature'],['code-static'])
        self.assertEqual(combined['ranges'][0]['counts'],{})

    def test_tampered_numeric_graph_witness_or_counts_refuses(self):
        self.hucard();value=static.export_static_atlas(self.image,declarations_path=self.roots)
        for mode in ('original','offset','encoded','counts','policy'):
            bad=copy.deepcopy(value)
            if mode=='original':bad['extensions']['static']['documents'][0]['sha256']='a'*64
            elif mode=='offset':bad['extensions']['static']['identities'][0]['source_offsets']=[1,2]
            elif mode=='encoded':bad['extensions']['static']['identities'][0]['raw_data']=[0xEA,0xEA]
            elif mode=='counts':bad['ranges'][0]['counts']={'invented':1}
            else:bad['extensions']['static']['policy']['routine_closure']=True
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError):atlas.validate_atlas(bad)
        self.image.write_bytes(b'\xEA'*8192)
        with self.assertRaises(ValueError):atlas.validate_atlas(value,self.image)

    def test_unsupported_multi_source_formats_stop_explicitly(self):
        self.image.write_bytes(b'\xEA'*8192)
        self.roots.write_text(json.dumps(dict(format='pce-declared-source-set-1')))
        with self.assertRaisesRegex(ValueError,'source sets, overlays and CD-sector'):
            static.export_static_atlas(self.image,declarations_path=self.roots)
        with self.assertRaises(ValueError):static.export_static_atlas(self.image)
        with self.assertRaises(ValueError):static.export_static_atlas(self.image,declarations_path=self.roots,discovery_path=self.root)


if __name__=='__main__':unittest.main()
