"""Declared cheats through the real host (#148), on an authored card; no card bytes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_boot_state_host import HEADLESS, authored_card

TICKS = '3000000'  # About eight completed frames.


@unittest.skipUnless(HEADLESS.is_file(), 'pce-headless is not built')
class CheatHostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.card = self.root/'card.pce'
        self.card.write_bytes(authored_card())

    def run_host(self, *extra):
        result = subprocess.run([str(HEADLESS), '--system-card-reset', 'super', str(self.card), '10000000', TICKS, 'hybrid',
                                 '--video-output', 'continuous', *extra],
                                capture_output=True, text=True, timeout=120)
        return result.returncode, (json.loads(result.stdout) if result.stdout.strip() else None), result.stderr

    def test_cheats_write_once_per_completed_frame_and_mark_the_run(self):
        code, report, err = self.run_host('--cheat', 'gold,freeze,1F2D16,0F27', '--cheat', 'ring,once,1F2D23,FF',
                                          '--cheat', 'hp,freeze,1F2D18,from:1F2D1E:2')
        self.assertEqual(code, 0, err)
        frames = report['video_output']['frames']
        self.assertGreater(frames, 2)
        self.assertEqual(report['cheats']['gold'], {'mode': 'freeze', 'writes': frames, 'bytes_changed': 2})
        self.assertEqual(report['cheats']['ring']['writes'], 1)
        self.assertEqual(report['cheats']['hp']['writes'], frames)
        self.assertIs(report['qualification_evidence'], False)
        code, plain, err = self.run_host()
        self.assertEqual(code, 0, err)
        self.assertNotIn('cheats', plain); self.assertNotIn('qualification_evidence', plain)

    def test_cheats_on_rom_or_inside_evidence_tools_are_refused(self):
        code, _, err = self.run_host('--cheat', 'rom,freeze,000010,00')
        self.assertNotEqual(code, 0); self.assertIn('outside RAM', err)
        code, _, err = self.run_host('--cheat', 'gold,freeze,1F2D16,00', '--code-capture', str(self.root/'capture.json'))
        self.assertNotEqual(code, 0); self.assertIn('cheats exclude', err)
        code, _, err = self.run_host('--cheat', 'bad')
        self.assertNotEqual(code, 0)
        result = subprocess.run([str(HEADLESS), '--system-card-reset', 'super', str(self.card), '10000000', TICKS, 'hybrid',
                                 '--cheat', 'gold,freeze,1F2D16,00'], capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0); self.assertIn('continuous', result.stderr)  # No frames: refused, not silent.


if __name__ == '__main__':
    unittest.main()
