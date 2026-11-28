"""Real authored history lowering exercises both observer channels without builds."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

from pcerecomp import history, snapshots
from pcerecomp.verification_epoch import current_epoch


ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('lowering_benchmark_workflow',
    ROOT/'examples/checkpoint-continuation/workflow.py')
WORKFLOW=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKFLOW)


class LoweringBenchmarkTests(unittest.TestCase):
    def test_real_v3_history_all_phases_observe_native_reader(self):
        original_snapshot_read=snapshots._read
        original_history_read=history._read
        original_revalidate=history.AdmittedHistory.revalidate
        with tempfile.TemporaryDirectory(prefix='pce-history-benchmark-test-') as folder:
            root=Path(folder)
            fixtures=WORKFLOW.fixture.prepare_fixture(root/'inputs',history_inputs=257)
            report=WORKFLOW.benchmark_lowering(fixtures,root/'benchmark.json',
                fresh_gate=WORKFLOW.continuation._reemit_fresh)
            self.assertTrue(report['passed'])
            self.assertEqual([phase['actual_emitter_calls'] for phase in report['phases']],
                             [4,2,2,4,4])
            standalone=report['phases'][-1]
            self.assertEqual(standalone['label'],'standalone')
            self.assertFalse(standalone['shared_project_epoch'])
            self.assertEqual(standalone['metrics']['snapshot_revalidate_calls'],0)
            self.assertGreater(standalone['metrics']['history_raw_reads'],0)
            self.assertGreater(standalone['metrics']['history_raw_bytes'],0)
            self.assertGreater(standalone['metrics']['history_revalidate_calls'],0)
            self.assertGreater(standalone['metrics']['history_revalidated_paths'],0)
            self.assertEqual(report['bindings_before'],report['bindings_after'])
            self.assertEqual(report['tool_before'],report['tool_after'])
        self.assertIs(snapshots._read,original_snapshot_read)
        self.assertIs(history._read,original_history_read)
        self.assertIs(history.AdmittedHistory.revalidate,original_revalidate)
        self.assertIsNone(current_epoch())


if __name__=='__main__':unittest.main()
