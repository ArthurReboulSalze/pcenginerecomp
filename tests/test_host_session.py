"""A real headless host launched through the shared session is journaled."""
import os
from pathlib import Path
import tempfile
import unittest

from pcerecomp import process_journal as pj
from pcerecomp.host_session import owned_session

ROOT = Path(__file__).resolve().parents[1]
EXE = '.exe' if os.name == 'nt' else ''
HEADLESS = Path(os.environ.get('PCE_TEST_HEADLESS', ROOT/'build'/('pce-headless'+EXE)))


@unittest.skipUnless(HEADLESS.is_file(), 'pce-headless is not built')
class HostSessionJournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.journal = self.root/'journal'
        card = self.root/'card.pce'
        image = bytearray([0xEA]*8192); image[8190:] = b'\x00\xE0'; card.write_bytes(image)
        self.argv = [str(HEADLESS), '--hucard-reset', 'base', str(card), '1000000', '100000000', 'native',
                     '--rom-header', 'none', '--rom-encoding', 'linear', '--audio-output', 'off',
                     '--dev-port', '0', '--dev-start-paused', 'on', '--wall-seconds', '20']
        previous = os.environ.get('PCE_PROCESS_JOURNAL')
        os.environ['PCE_PROCESS_JOURNAL'] = str(self.journal)
        self.addCleanup(lambda: os.environ.pop('PCE_PROCESS_JOURNAL') if previous is None
                        else os.environ.__setitem__('PCE_PROCESS_JOURNAL', previous))

    def test_clean_quit_is_journaled_as_ending_itself(self):
        with owned_session(self.argv, self.root, 'clean') as client:
            self.assertEqual(client.call('status')['frame'], 0)
        events = pj.read_events(self.journal)
        self.assertEqual([e['event'] for e in events], ['start', 'exit'])
        self.assertEqual((events[1]['exit_code'], events[1]['outcome'], events[1]['ended_by'], events[1]['label']),
                         (0, 'normal', 'self', 'clean'))
        self.assertEqual(events[0]['pid'], events[1]['pid'])

    def test_owner_failure_retires_the_host_and_says_so(self):
        with self.assertRaises(RuntimeError):
            with owned_session(self.argv, self.root, 'abandoned') as client:
                client.call('status')
                raise RuntimeError('authored controller failure')
        exit_event = pj.read_events(self.journal)[-1]
        self.assertEqual(exit_event['event'], 'exit')
        self.assertIn(exit_event['ended_by'], ('owner-terminate', 'owner-kill'))
        self.assertNotEqual(exit_event['exit_code'], 0)
        self.assertEqual(pj.unfinished(pj.read_events(self.journal)), [])
        notes = [line for path in self.root.rglob('*stderr*') for line in path.read_text(errors='replace').splitlines()
                 if line.startswith('[host_session] abandoned: still running')]
        self.assertEqual(len(notes), 1, 'the host log does not say its owner ended it')
        self.assertIn('no final report was written', notes[0])


if __name__ == '__main__':
    unittest.main()
