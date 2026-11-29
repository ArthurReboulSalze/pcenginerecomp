"""Authored finite input timelines refuse foreign infinite-loop semantics."""
import unittest

from pcerecomp import replay_inputs as replay
import tests.test_replay_inputs as fixtures


class LoopOffsetGuardTests(unittest.TestCase):
    setUp = fixtures.ReplayInputTests.setUp
    bk2 = fixtures.ReplayInputTests.bk2

    def test_absent_empty_and_whitespace_loop_offset_remain_finite(self):
        # .NET String.IsNullOrWhiteSpace means no loop in the pinned reader.
        for header in ({}, {'LoopOffset': ''}, {'LoopOffset': '   '}, {'LoopOffset': '\t'}):
            with self.subTest(header=header):
                recording = replay.import_bk2(self.bk2(header=header), self.source)
                self.assertEqual(recording['frame_count'], 2)
                self.assertEqual(recording['runs'], [dict(frames=1, masks=[21]), dict(frames=1, masks=[42])])

    def test_zero_valid_nonzero_and_malformed_loop_offsets_refuse(self):
        # Zero is an actual loop start, not a false/disabled flag. Malformed
        # offsets also cannot be silently converted to a finite timeline.
        for offset in ('0', '1', '-1', '+0', '00', ' 0 ', '2147483647',
                       '2147483648', '-2147483649', 'NaN', 'null', '1.0', '0x0', 'invalid'):
            with self.subTest(offset=offset):
                movie = self.bk2(header={'LoopOffset': offset})
                with self.assertRaisesRegex(ValueError, 'looping playback is unsupported'):
                    replay.import_bk2(movie, self.source)


if __name__ == '__main__':
    unittest.main()
