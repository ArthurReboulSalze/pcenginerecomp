"""Quick save/load host actions (#148) through the development port; authored sandbox only."""
from pathlib import Path
import tempfile
import unittest

from scripts.dev_client import DevError
from test_dev_server_cli import HEADLESS, RunningSandbox


@unittest.skipUnless(HEADLESS.is_file(), 'pce-headless is not built')
class QuickStateTests(unittest.TestCase):
    def start(self, tmp, *extra):
        app = RunningSandbox(HEADLESS, Path(tmp), memory_write=True, bios=True, extra_options=list(extra))
        self.addCleanup(app.close)
        return app.client

    def test_quick_load_returns_ram_to_the_quick_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            states = Path(tmp)/'states'; states.mkdir()
            client = self.start(tmp, '--quick-state-dir', str(states))
            client.write_memory(0x100100, b'\x11', b'\x00')
            saved_frame = client.call('status')['frame']
            client.call('hotkey', action='quick_save')
            client.advance(2)  # Actions run between dispatch calls, before the frames.
            self.assertTrue((states/'quick.pcec').is_file())
            self.assertFalse((states/'quick-new.pcec').exists())
            client.write_memory(0x100100, b'\x22', b'\x11')
            client.call('hotkey', action='quick_load')
            client.advance(1)
            # One frame past the saved one: the pending step counts from the restored
            # frame, not toward the absolute target it had before the load.
            self.assertEqual(client.call('status')['frame'], saved_frame + 1)
            self.assertEqual(client.read_memory(0x100100, 1), b'\x11')
            actions = client.call('status')['host']['host_actions']
            self.assertEqual((actions['quick_saves'], actions['quick_loads'], actions['pending'], actions['last_error']),
                             (1, 1, 0, ''))
            client.call('hotkey', action='quick_save')  # The slot is replaced, never duplicated.
            client.advance(1)
            self.assertEqual(sorted(p.name for p in states.iterdir()), ['quick.pcec'])

    def test_a_quick_state_loads_in_a_later_session_and_keeps_its_memory_card(self):
        # A save session's --bram seed changes every launch, so quick states
        # are not bound to it; and a load keeps the current BRAM (the card).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); states = root/'states'; states.mkdir()
            first, second = root/'first.bram', root/'second.bram'
            first.write_bytes(b'HUBM' + bytes(2044)); second.write_bytes(b'HUBM' + bytes(range(256))*7 + bytes(252))
            app = RunningSandbox(HEADLESS, root, memory_write=True, bios=True,
                                 extra_options=['--quick-state-dir', str(states), '--bram', str(first)])
            try:
                app.client.write_memory(0x100100, b'\x33', b'\x00')
                app.client.call('hotkey', action='quick_save'); app.client.advance(1)
            finally:
                app.close()
            out = root/'out.bram'
            app = RunningSandbox(HEADLESS, root, memory_write=True, bios=True,
                                 extra_options=['--quick-state-dir', str(states), '--bram', str(second), '--bram-out', str(out)])
            try:
                app.client.call('hotkey', action='quick_load'); app.client.advance(1)
                self.assertEqual(app.client.read_memory(0x100100, 1), b'\x33')
                self.assertEqual(app.client.call('status')['host']['host_actions']['last_error'], '')
                app.client.call('quit')
                app.process.wait(timeout=30)
            finally:
                app.close()
            self.assertEqual(out.read_bytes(), second.read_bytes())

    def test_misconfigured_or_unknown_actions_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self.start(tmp)
            for action in ('quick_save', 'quick_load', 'screenshot', 'rewind'):
                with self.subTest(action=action), self.assertRaises(DevError):
                    client.call('hotkey', action=action)
        with tempfile.TemporaryDirectory() as tmp:
            states = Path(tmp)/'states'; states.mkdir()
            client = self.start(tmp, '--quick-state-dir', str(states))
            client.call('hotkey', action='quick_load')  # Nothing saved yet: reported, not fatal.
            client.advance(1)
            self.assertIn('no quick state', client.call('status')['host']['host_actions']['last_error'])


if __name__ == '__main__':
    unittest.main()
