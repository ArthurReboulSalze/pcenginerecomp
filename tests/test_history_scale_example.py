"""Authored history models stay separate from later measured guest execution."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from pcerecomp import history, project

spec=importlib.util.spec_from_file_location('history_scale_fixture',Path(__file__).resolve().parents[1]/'examples/checkpoint-continuation/fixture.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)

class HistoryScaleExampleTests(unittest.TestCase):
    def test_prepares_257_originals_and_one_additive_identity_without_fake_fresh_work(self):
        with tempfile.TemporaryDirectory() as folder:
            rows=fixture.prepare_fixture(Path(folder)/'models',history_inputs=257)
            a=history.load_history(rows['source']['observations']);b=history.load_history(rows['destination']['observations'])
            self.assertEqual((len(a.index['inputs']),len(b.index['inputs'])),(257,258))
            self.assertEqual((len(a.instructions),len(b.instructions)),(12,13))
            self.assertEqual(b.index['selection_stages'][:-1],a.index['selection_stages'])
            self.assertEqual(a.index['historical_totals']['retired_instructions'],257*12)
            self.assertEqual(b.index['historical_totals']['retired_instructions'],257*12+1)
            self.assertFalse(a.index['execution_evidence']);self.assertFalse(b.index['execution_evidence'])
            old={r['sha256']:r for r in a.index['inputs']}
            self.assertTrue(old.keys() <= {r['sha256'] for r in b.index['inputs']})
            for digest in old:
                self.assertEqual((a.index_path.parent/'captures'/(digest+'.json')).read_bytes(),(b.index_path.parent/'captures'/(digest+'.json')).read_bytes())
            for row in rows.values():
                checked=project.verify(row['descriptor'])
                manifest=project._module_manifest(checked['files']['module_manifest'])
                self.assertEqual(manifest['observation_history_schema'],3)
    def test_invalid_model_count_refuses_before_output(self):
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'absent'
            for value in (True,-1,1,256,4096):
                with self.subTest(value=value),self.assertRaises(ValueError):fixture.prepare_fixture(output,history_inputs=value)
                self.assertFalse(output.exists())

if __name__=='__main__':unittest.main()
