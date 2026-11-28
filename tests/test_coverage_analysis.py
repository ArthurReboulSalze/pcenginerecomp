"""Independent literal file-coordinate advice; no suggestions become code."""
import copy
from pathlib import Path
import tempfile
import unittest

from pcerecomp.coverage_atlas import export_atlas
from pcerecomp.coverage_analysis import analyze_atlas


class CoverageAdviceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name)/'authored.bin'
        self.source.write_bytes(b'\x02\x40\x07\x40'+b'\0'*70+b'\xff'*65+b'abc')
        self.atlas = export_atlas(self.source)

    def span(self, start, length, nature):
        return dict(start=start,length=length,nature=[nature],evidence=['reported'],counts={})

    def test_gaps_merge_and_priorities_have_no_execution_authority(self):
        self.atlas['ranges']=[self.span(0,2,'code-observed'),self.span(4,3,'unknown'),self.span(8,10,'data')]
        original=copy.deepcopy(self.atlas)
        report=analyze_atlas(self.atlas)
        self.assertEqual([(r['start'],r['length']) for r in report['residuals']],[(2,6),(18,124)])
        self.assertEqual(report['residuals'][0]['neighbor_natures'],['code-observed','data'])
        self.assertTrue(report['advisory']);self.assertFalse(report['execution_evidence'])
        self.assertEqual(self.atlas,original)

    def test_literal_padding_runs_do_not_change_unknown_classification(self):
        report=analyze_atlas(self.atlas,self.source,padding=True)
        self.assertEqual([(r['start'],r['length'],r['value']) for r in report['padding_suggestions']],[(4,70,0),(74,65,255)])
        self.assertEqual(report['residuals'][0]['length'],142)
        self.assertEqual(self.atlas['ranges'],[])

    def test_explicit_pointer_hypothesis_is_not_cpu_mapping_or_code(self):
        self.atlas['ranges']=[self.span(7,1,'data')]
        report=analyze_atlas(self.atlas,self.source,pointer_range=(0,4),pointer_base=0x4000)
        self.assertEqual([r['target_offset'] for r in report['pointer_entries']],[2,7])
        self.assertEqual(report['pointer_entries'][1]['target_natures'],['data'])
        self.assertEqual(report['pointer_entries'][0]['evidence'],'caller_mapping_hypothesis')
        for options in ({'pointer_range':(0,4)},{'pointer_base':0x4000},{'pointer_range':(0,3),'pointer_base':0}):
            with self.subTest(options=options),self.assertRaises(ValueError):analyze_atlas(self.atlas,self.source,**options)

    def test_caps_and_changed_source_fail_closed(self):
        self.atlas['ranges']=[self.span(1,1,'data'),self.span(4,1,'data')]
        report=analyze_atlas(self.atlas,max_regions=1)
        self.assertEqual(report['residual_count'],3);self.assertTrue(report['residuals_truncated'])
        report=analyze_atlas(self.atlas,self.source,padding=True,max_regions=1)
        self.assertEqual(len(report['padding_suggestions']),1);self.assertTrue(report['padding_truncated'])
        self.source.write_bytes(b'x'*142)
        with self.assertRaisesRegex(ValueError,'SHA256'):analyze_atlas(self.atlas,self.source)
        for options in ({'padding':1},{'max_regions':True},{'max_regions':0},{'min_gap':0}):
            with self.subTest(options=options),self.assertRaises(ValueError):analyze_atlas(self.atlas,**options)

    def test_padding_runs_cross_chunk_boundaries(self):
        self.source.write_bytes(b'a'*65530+b'\0'*80+b'b')
        report=analyze_atlas(export_atlas(self.source),self.source,padding=True)
        self.assertEqual([(r['start'],r['length']) for r in report['padding_suggestions']],[(65530,80)])


if __name__=='__main__':unittest.main()
