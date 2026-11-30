"""Frame-latched video state over the real loopback development server."""
from pathlib import Path
import tempfile
import unittest

from scripts.dev_client import DevError
from tests.test_dev_server_cli import RunningSandbox, HEADLESS


@unittest.skipUnless(HEADLESS.exists(), 'headless host required')
class VideoStateTcpTests(unittest.TestCase):
    def test_latched_vram_satb_palette_and_lines_match_the_authored_program(self):
        words = [(index * 37 + 5) & 0xFFFF for index in range(256)]
        with tempfile.TemporaryDirectory() as tmp:
            app = RunningSandbox(HEADLESS, Path(tmp), satb_words=words)
            try:
                client = app.client
                with self.assertRaises(DevError):  # Nothing latched before capture is on.
                    client.read_video_state()
                self.assertTrue(client.capture_video_state(True))
                with self.assertRaises(DevError):  # Still nothing: no frame completed since.
                    client.read_video_state()
                client.advance(3)
                state = client.read_video_state()
                status = client.call('status')
                self.assertEqual(state['sequence'], status['frame'])
                # The program wrote the words at VRAM $1000 and armed SATB DMA from there.
                self.assertEqual(state['vram'][0x1000:0x1100], words)
                self.assertEqual(state['satb'], words)
                self.assertEqual(state['palette'][0], 7)  # Blue backdrop written through the VCE.
                self.assertTrue(any(state['line_displayed']))
                # The program is idle once set up: every displayed line used the latch.
                self.assertEqual((state['vram_changes_displayed'], state['color_changes_displayed']), (0, 0))
                self.assertEqual(len(state['vram_bytes']), 65536)
                self.assertFalse(client.capture_video_state(False))
                with self.assertRaises(DevError):
                    client.read_video_state()
                with self.assertRaises(DevError):
                    client.call('capture_video_state', on=2)
                client.call('quit');app.process.communicate(timeout=5)
            finally:
                app.close()


if __name__ == '__main__':
    unittest.main()
