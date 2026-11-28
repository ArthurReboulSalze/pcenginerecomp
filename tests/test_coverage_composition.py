"""Authored multi-producer evidence with independently expected non-addition."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import coverage_atlas as atlas,coverage_composition as composition,history
from tests.test_history import capture,row,MPR


class CoverageCompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'authored.bin'
        self.source.write_bytes(bytes.fromhex('A9 2A A2 07 EA'))
        self.serial=0
        fixed=patch.object(composition,'_producer',return_value=dict(name='pcenginerecomp-coverage-composition',revision='a'*40,source_sha256='b'*64))
        fixed.start();self.addCleanup(fixed.stop)

    def exported(self,rows=None,*,mapped=True,abi=29):
        self.serial+=1;path=self.root/('capture-'+str(self.serial)+'.json')
        path.write_text(json.dumps(capture(rows or [row(native=2,interpreted=3)],abi=abi)))
        return atlas.export_atlas(self.source,capture_path=path,physical_base=0x100000 if mapped else None),path

    def test_duplicate_layers_and_raw_contributions_count_once(self):
        first,_=self.exported()
        value=composition.compose_atlases([first,first],source_path=self.source)
        self.assertEqual(len(value['extensions']['composition']['layers']),1)
        self.assertEqual(value['identities'][0]['native_hits'],2)
        self.assertEqual(value['identities'][0]['interpreted_hits'],3)
        self.assertEqual(value['ranges'][0]['counts'],{})
        layer=value['extensions']['composition']['layers'][0]
        self.assertEqual(layer['document'],first)
        self.assertEqual(layer['sha256'],hashlib.sha256(atlas.canonical_bytes(first)).hexdigest())

    def test_range_overlaps_retain_each_producer_counts_and_conflicting_natures(self):
        first,_=self.exported();other=atlas.export_atlas(self.source)
        other['producer']['name']='external-model'
        other['ranges']=[dict(start=1,length=3,nature=['padding'],evidence=['external-unverified'],counts={'reported-reads':99})]
        value=composition.compose_atlases([other,first])
        self.assertEqual([(r['start'],r['length']) for r in value['ranges']],[(0,1),(1,1),(2,2)])
        self.assertEqual(value['ranges'][1]['nature'],['code-observed','padding'])
        self.assertTrue(all(r['counts']=={} for r in value['ranges']))
        ext=value['extensions']['composition'];layers={row['sha256']:row['document'] for row in ext['layers']}
        original_counts=[layers[ref['layer_sha256']]['ranges'][ref['range_index']]['counts'] for ref in ext['range_layers'][1]['contributors']]
        self.assertIn({'reported-reads':99},original_counts)
        self.assertIn(dict(historical_native_hits=2,historical_interpreted_hits=3),original_counts)
        self.assertEqual(value,composition.compose_atlases([first,other]))

    def test_capture_and_history_metadata_union_does_not_double_count(self):
        first,path=self.exported(abi=18)
        admitted=history.compose_history([path],self.root/'history')
        historic=atlas.export_atlas(self.source,history_path=admitted.index_path,physical_base=0x100000)
        value=composition.compose_atlases([historic,first],source_path=self.source)
        self.assertEqual(len(value['identities'][0]['contributions']),1)
        self.assertEqual(value['identities'][0]['native_hits'],2)
        self.assertEqual(value['identities'][0]['interpreted_hits'],3)
        original=next(item for item in value['inputs'] if item['kind']=='capture')
        self.assertEqual(original['metadata']['runtime_abi'],18)
        self.assertEqual(original['metadata']['observation_count'],1)

    def test_later_omitted_history_contribution_remains_only_in_its_original_policy(self):
        first,path=self.exported([row(native=2)])
        later,later_path=self.exported([row(native=11)])
        old=history.compose_history([path],self.root/'old')
        new=history.compose_history([later_path],self.root/'new',baseline_history=old.index_path)
        historic=atlas.export_atlas(self.source,history_path=new.index_path,physical_base=0x100000)
        value=composition.compose_atlases([historic,later])
        self.assertEqual(historic['identities'][0]['native_hits'],2)
        self.assertEqual(value['identities'][0]['native_hits'],13)
        self.assertIn('not a history selection policy',value['extensions']['composition']['count_policy'])
        retained=next(layer['document'] for layer in value['extensions']['composition']['layers'] if layer['document']==historic)
        self.assertEqual(retained,historic)
        self.assertEqual(retained['identities'][0]['native_hits'],2)

    def test_partial_projection_is_unmapped_and_full_mpr_stays_distinct(self):
        mapped,path=self.exported()
        unmapped=atlas.export_atlas(self.source,capture_path=path)
        value=composition.compose_atlases([mapped,unmapped])
        self.assertIsNone(value['identities'][0]['source_offsets'])
        self.assertEqual(value['extensions']['composition']['identity_layers'][0]['projection'],'partial-projection-unmapped')
        other_mpr=list(MPR);other_mpr[6]=133
        other,_=self.exported([row(mpr=other_mpr,native=4)])
        self.assertEqual(len(composition.compose_atlases([mapped,other])['identities']),2)

    def test_conflicting_input_metadata_counts_offsets_and_source_refuse(self):
        first,_=self.exported()
        for mode in ('metadata','counts','offsets','source'):
            other=copy.deepcopy(first)
            if mode=='metadata':other['inputs'][0]['metadata']['runtime_abi']=18
            elif mode=='counts':
                other['identities'][0]['native_hits']=7
                other['identities'][0]['contributions'][0]['native_hits']=7
            elif mode=='offsets':other['identities'][0]['source_offsets']=[2,3]
            else:other['source']['sha256']='f'*64
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError):composition.compose_atlases([first,other])

    def test_composition_tampering_rederived_by_generic_atlas_loader(self):
        first,_=self.exported();value=composition.compose_atlases([first])
        for mode in ('counts','layer','refs','policy','offsets'):
            other=copy.deepcopy(value)
            if mode=='counts':other['ranges'][0]['counts']['invented']=1
            elif mode=='layer':other['extensions']['composition']['layers'][0]['document']['producer']['name']='changed'
            elif mode=='refs':other['extensions']['composition']['range_layers'][0]['contributors'][0]['range_index']=99
            elif mode=='policy':other['extensions']['composition']['count_policy']='silently overridden'
            else:other['identities'][0]['source_offsets']=None
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError):atlas.validate_atlas(other)
        path=self.root/'composite.json';atlas.write_atlas(value,path)
        self.assertEqual(atlas.load_atlas(path,self.source),value)

    def test_source_validation_checks_original_mapping_even_when_top_is_unmapped(self):
        first,path=self.exported();wrong=copy.deepcopy(first)
        wrong['identities'][0]['source_offsets']=[2,3]
        unmapped=atlas.export_atlas(self.source,capture_path=path)
        value=composition.compose_atlases([wrong,unmapped])
        self.assertIsNone(value['identities'][0]['source_offsets'])
        with self.assertRaisesRegex(ValueError,'witness'):atlas.validate_atlas(value,self.source)

    def test_nested_layers_empty_overflow_and_originals_not_modified(self):
        first,_=self.exported();before=atlas.canonical_bytes(first)
        value=composition.compose_atlases([first])
        with self.assertRaisesRegex(ValueError,'Nested'):composition.compose_atlases([value])
        for rows in ([],[first]*33):
            with self.assertRaises(ValueError):composition.compose_atlases(rows)
        self.assertEqual(atlas.canonical_bytes(first),before)

    def test_distinct_original_byte_budget_refuses_before_graph_merge(self):
        first,_=self.exported();second=copy.deepcopy(first);second['producer']['name']='other-author'
        one=len(atlas.canonical_bytes(first));two=len(atlas.canonical_bytes(second))
        bound=max(one,two)+min(one,two)//2
        self.assertLess(max(one,two),bound);self.assertGreater(one+two,bound)
        # Both layers fit separately. An impossible aggregate is refused
        # before overlapping lineage is merged or a larger result is built.
        with patch.object(atlas,'MAX_ATLAS_BYTES',bound),patch.object(composition,'_merge_metadata',side_effect=AssertionError('merge must not run')):
            with self.assertRaisesRegex(ValueError,'aggregate original layer bytes'):
                composition.compose_atlases([first,second])
        # Repeated identical originals consume only their single retained body.
        value=composition.compose_atlases([first,first])
        self.assertEqual(len(value['extensions']['composition']['layers']),1)

    def test_identity_union_bound_is_enforced_during_collection(self):
        first,_=self.exported();second,_=self.exported([row(0x4004,(0xEA,),native=1)])
        with patch.object(atlas,'MAX_IDENTITIES',1):
            with self.assertRaisesRegex(ValueError,'identity union'):
                composition.compose_atlases([first,second])


if __name__=='__main__':unittest.main()
