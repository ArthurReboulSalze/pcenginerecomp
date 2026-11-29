"""Authored route-qualification plans, phase ordering and boundary comparison.

The end-to-end path needs a built consumer and a real route; it is qualified
privately on a retail movie. These tests cover the contract around it.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import route_qualification as rq


class RouteQualificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'recipe.toml').write_text('', encoding='utf-8')

    def plan(self, name='plan.json', **changes):
        value = dict(format=rq.PLAN_FORMAT, schema=1, recipe='recipe.toml', boundaries=[100, 200, 300],
                     endpoints=[200, 300], forks=[dict(seed=100, frames=50)])
        value.update(changes)
        value = {k: v for k, v in value.items() if v is not None}
        path = self.root/name; path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def test_plan_defaults_and_relative_paths(self):
        plan = rq.load_plan(self.plan(endpoints=None, forks=None))
        self.assertEqual(plan['recipe'], (self.root/'recipe.toml').resolve())
        self.assertEqual((plan['endpoints'], plan['forks'], plan['step_frames'], plan['capture_limit']),
                         ([300], [], 600, 1048576))
        self.assertIsNone(plan['toolchain_root'])

    def test_invalid_plans_refuse(self):
        cases = dict(format=dict(format='other'), schema=dict(schema=2), unknown=dict(extra=1),
                     missing_recipe=dict(recipe='missing.toml'), empty=dict(boundaries=[]),
                     unsorted=dict(boundaries=[200, 100]), duplicate=dict(boundaries=[100, 100]),
                     zero=dict(boundaries=[0]), boolean=dict(boundaries=[True]),
                     endpoint_not_boundary=dict(endpoints=[250]), fork_seed=dict(forks=[dict(seed=150, frames=5)]),
                     fork_fields=dict(forks=[dict(seed=100)]), fork_dupe=dict(forks=[dict(seed=100, frames=5)]*2),
                     step=dict(step_frames=601), build=dict(build=dict(compiler='x')),
                     cmake=dict(build=dict(cmake_args=[1])))
        for name, change in cases.items():
            with self.subTest(case=name), self.assertRaises(rq.RouteError):
                rq.load_plan(self.plan(name+'.json', **change))
        bad = self.root/'bad.json'; bad.write_text('{', encoding='utf-8')
        with self.assertRaises(rq.RouteError):
            rq.load_plan(bad)

    def test_status_comparison_ignores_only_the_execution_tier(self):
        host = dict(cpu=dict(a=1), vdc=dict(x=2), native_steps=5, interpreter_steps=0, execution_policy='native')
        left = dict(frame=10, ticks=99, host=host)
        right = dict(frame=10, ticks=99, host=dict(host, native_steps=0, interpreter_steps=5, execution_policy='reference'))
        self.assertEqual(rq.status_differences(left, right), [])
        self.assertEqual(rq.status_differences(left, dict(right, ticks=98)), ['ticks'])
        self.assertEqual(rq.status_differences(left, dict(right, host=dict(right['host'], cpu=dict(a=2)))), ['host.cpu'])
        extra = dict(right, host=dict(right['host'], audio_output={}))
        self.assertEqual(rq.status_differences(left, extra), ['host fields: audio_output'])

    def test_phases_run_in_order_under_one_plan_and_source(self):
        source = dict(revision='r', source_sha256='s', source_files=1)
        out = self.root/'out'
        with patch.object(rq, '_source', return_value=source):
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'qualify')
            with patch.object(rq, 'baseline', side_effect=lambda plan, o, s: (Path(o)/'baseline').mkdir() or {}):
                receipt = rq.run_phase(self.plan(), out, 'baseline')
            self.assertTrue(receipt['passed'])
            self.assertTrue((out/'baseline'/'receipt.json').is_file())
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'baseline')
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'qualify')
            changed = self.plan('changed.json', boundaries=[100, 200, 300, 400], endpoints=[400])
            with self.assertRaises(rq.RouteError):
                rq.run_phase(changed, out, 'native-build')
        with patch.object(rq, '_source', return_value=dict(source, source_sha256='other')):
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'native-build')

    def test_failed_phase_keeps_a_failed_receipt_and_blocks_the_next(self):
        source = dict(revision='r', source_sha256='s', source_files=1)
        out = self.root/'out'
        def broken(plan, o, s):
            (Path(o)/'baseline').mkdir()
            raise rq.RouteError('authored failure')
        with patch.object(rq, '_source', return_value=source), patch.object(rq, 'baseline', side_effect=broken):
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'baseline')
            receipt = json.loads((out/'baseline'/'receipt.json').read_bytes())
            self.assertFalse(receipt['passed']); self.assertIn('authored failure', receipt['error'])
            with self.assertRaises(rq.RouteError):
                rq.run_phase(self.plan(), out, 'native-build')


if __name__ == '__main__':
    unittest.main()
