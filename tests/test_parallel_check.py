"""Parallel check runner: quick jobs first, fail-fast, durations and rerun-failed."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

from scripts import parallel_check


def module(body):
    return f'import unittest\nclass T(unittest.TestCase):\n    def test_case(self):\n        {body}\n'


class ParallelCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name);(self.root/'tests').mkdir()
        self.build = self.root/'build'

    def write(self, name, body):
        (self.root/'tests'/(name+'.py')).write_text(module(body), encoding='utf-8')

    def run_check(self, native=(), **options):
        out = io.StringIO()
        code = parallel_check.run(self.root, self.build, None, list(native), jobs=4, python_timeout=120, out=out, **options)
        return code, out.getvalue()

    def test_all_jobs_pass_and_durations_are_recorded(self):
        for index in range(5):
            self.write(f'test_pass{index}', 'self.assertTrue(True)')
        native = [('native-ok', [sys.executable, '-c', 'pass'], None)]
        code, text = self.run_check(native)
        self.assertEqual(code, 0, text)
        self.assertIn('All 6 jobs passed; 5 Python tests ran', text)
        durations = json.loads((self.build/parallel_check.DURATIONS).read_text(encoding='utf-8'))
        self.assertEqual(set(durations), {f'test_pass{i}' for i in range(5)} | {'native-ok'})
        self.assertFalse((self.build/parallel_check.FAILED).exists())

    def test_a_failing_quick_job_stops_the_run_and_rerun_covers_only_the_rest(self):
        self.write('test_check_cli', 'self.fail("suite count changed")')
        for index in range(3):
            self.write(f'test_slow{index}', 'self.assertTrue(True)')
        code, text = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn('FAILED test_check_cli', text)
        self.assertIn('suite count changed', text)  # The failing log tail is shown.
        self.assertNotIn('ok test_slow', text)       # Nothing else started after the quick failure.
        rerun = json.loads((self.build/parallel_check.FAILED).read_text(encoding='utf-8'))
        self.assertEqual(rerun, ['test_check_cli', 'test_slow0', 'test_slow1', 'test_slow2'])
        self.write('test_check_cli', 'self.assertTrue(True)')
        code, text = self.run_check(rerun_failed=True)
        self.assertEqual(code, 0, text)
        self.assertIn('All 4 jobs passed', text)
        self.assertFalse((self.build/parallel_check.FAILED).exists())

    def test_rerun_without_recorded_failures_refuses(self):
        self.write('test_one', 'self.assertTrue(True)')
        code, text = self.run_check(rerun_failed=True)
        self.assertEqual(code, 2)
        self.assertIn('No rerunnable failures', text)

    def test_keep_going_runs_everything_and_orders_by_recorded_duration(self):
        self.write('test_bad', 'self.fail("broken")')
        self.write('test_good', 'self.assertTrue(True)')
        code, text = self.run_check(keep_going=True)
        self.assertEqual(code, 1)
        self.assertIn('ok test_good', text)
        self.assertEqual(parallel_check._order(['a', 'b', 'c', 'test_check_cli'], {'a': 1.0, 'b': 9.0}),
                         (['test_check_cli'], ['c', 'b', 'a']))  # Unknown first, then longest first.

    def test_compile_heavy_modules_never_exceed_their_slot_cap(self):
        marker = (self.root/'busy').as_posix()
        heavy = (f'import os, time  # cmake_args\n'
                 f'        try:\n            os.mkdir({marker!r})\n'
                 f'        except FileExistsError:\n            self.fail("two compile-heavy modules overlapped")\n'
                 f'        time.sleep(0.5); os.rmdir({marker!r})')
        for index in range(3):
            self.write(f'test_heavy{index}', heavy)
            self.write(f'test_light{index}', 'self.assertTrue(True)')
        self.assertEqual(parallel_check.heavy_modules(self.root), {f'test_heavy{i}' for i in range(3)})
        code, text = self.run_check(heavy_jobs=1)
        self.assertEqual(code, 0, text)

    def test_a_timeout_is_a_failure(self):
        native = [('native-hang', [sys.executable, '-c', 'import time; time.sleep(30)'], None)]
        out = io.StringIO()
        code = parallel_check.run(self.root, self.build, None, native, jobs=2, python_timeout=1, out=out)
        self.assertEqual(code, 1)
        self.assertIn('timed out', (self.build/parallel_check.LOGS/'native-hang.log').read_text(encoding='utf-8'))

    def test_a_missing_binary_is_a_failure_not_a_crash(self):
        self.write('test_pass', 'self.assertTrue(True)')
        native = [('native-missing', [str(self.root/'not-built.exe')], None)]
        code, text = self.run_check(native, keep_going=True)
        self.assertEqual(code, 1, text)
        self.assertIn('FAILED native-missing', text)
        self.assertIn('cannot start', (self.build/parallel_check.LOGS/'native-missing.log').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
