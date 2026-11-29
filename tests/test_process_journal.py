"""The process journal records real child processes in a temporary directory."""
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import process_journal as pj


def child(code):
    return subprocess.Popen([sys.executable, '-c', f'import sys; sys.exit({code})'])


class ProcessJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)/'journal'

    def events(self):
        return pj.read_events(self.directory)

    def test_start_and_exit_are_recorded_with_codes_and_attribution(self):
        for code in (0, 3):
            process = child(code)
            with pj.tracked(process, label=f'exit{code}', executable=sys.executable, evidence=self.temp.name,
                            directory=self.directory):
                process.wait(timeout=30)
        events = self.events()
        self.assertEqual([e['event'] for e in events], ['start', 'exit', 'start', 'exit'])
        exits = [e for e in events if e['event'] == 'exit']
        self.assertEqual([(e['exit_code'], e['outcome'], e['ended_by']) for e in exits],
                         [(0, 'normal', 'self'), (3, 'error', 'self')])
        self.assertEqual(exits[1]['exit_code_hex'], '0x00000003')
        start = events[0]
        self.assertEqual((start['image'], start['owner_pid'], start['label']), (Path(sys.executable).name, os.getpid(), 'exit0'))
        self.assertEqual(len(list(self.directory.glob('*.jsonl'))), 1)

    def test_owner_termination_is_attributed(self):
        process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        with pj.tracked(process, label='sleeper', executable=sys.executable, directory=self.directory) as record:
            record['ended_by'] = 'owner-terminate'
            process.terminate(); process.wait(timeout=30)
        exit_event = self.events()[-1]
        self.assertEqual(exit_event['ended_by'], 'owner-terminate')
        self.assertIn(exit_event['outcome'], ('error', 'signal'))

    def test_exit_code_classes(self):
        self.assertEqual(pj.classify_exit(None), 'unknown')
        self.assertEqual(pj.classify_exit(0), 'normal')
        self.assertEqual(pj.classify_exit(1), 'error')
        self.assertEqual(pj.classify_exit(-9), 'signal')
        with patch.object(pj.os, 'name', 'nt'):
            self.assertEqual(pj.classify_exit(0xC0000005), 'crash')

    def test_start_without_exit_is_reported_as_unfinished(self):
        process = child(0)
        pj.record_start(process, label='orphan', executable=sys.executable, directory=self.directory)
        process.wait(timeout=30)
        self.assertEqual([e['label'] for e in pj.unfinished(self.events())], ['orphan'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pj.main(['--directory', str(self.directory)])
        self.assertIn('no exit recorded', out.getvalue())

    def test_window_selection_and_corrupt_lines(self):
        process = child(0)
        with pj.tracked(process, label='window', executable=sys.executable, directory=self.directory):
            process.wait(timeout=30)
        day = next(self.directory.glob('*.jsonl'))
        with day.open('a', encoding='utf-8') as stream:
            stream.write('not json\n{"event":"exit"}\n')
        now = datetime.now(timezone.utc)
        self.assertEqual(len(pj.read_events(self.directory, since=now.replace(year=now.year-1), until=now)), 2)
        self.assertEqual(pj.read_events(self.directory, since=now.replace(year=now.year+1)), [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pj.main(['--directory', str(self.directory), '--around', now.isoformat(), '--seconds', '120'])
        self.assertIn('[window]', out.getvalue())

    def test_disabled_and_unwritable_journals_never_stop_the_caller(self):
        self.assertIsNone(pj.journal_directory(dict(PCE_PROCESS_JOURNAL='off')))
        self.assertEqual(pj.journal_directory(dict(PCE_PROCESS_JOURNAL=str(self.directory))), self.directory)
        blocker = Path(self.temp.name)/'blocker'; blocker.write_text('a file, not a directory')
        process = child(0)
        err = io.StringIO()
        with patch.object(pj, '_warned', False), contextlib.redirect_stderr(err):
            with pj.tracked(process, label='blocked', executable=sys.executable, directory=blocker/'journal'):
                process.wait(timeout=30)
        self.assertEqual(err.getvalue().count('process journal unavailable'), 1)


if __name__ == '__main__':
    unittest.main()
