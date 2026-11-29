"""Branch from a paused recorder-profile session that plays a bound input script.

Authored ROM and script only. Candidates run on CORE clones under the same
profile; the live scripted session is untouched and continues exactly as an
identical session that never branched.
"""
import copy
import os
from pathlib import Path
import tempfile
import unittest

from examples.widescreen.workflow import session
from scripts.dev_branches import encode_plans
from scripts.dev_client import DevError
from test_dev_server_cli import HEADLESS
from test_recorder_profile_cli import inputs, command

ENVIRONMENT = dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_RENDER_DRIVER='software', SDL_AUDIODRIVER='dummy')
FRAME_TICKS = 263*1365


def plan(masks, frames=3):
    return dict(id='candidate', steps=[dict(frames=frames, masks=masks)],
        observations=[dict(name='ram', address=0x1F0100, bytes=1)],
        checks=dict(invariants=[], reject=[], terminal=[], goals=[]),
        limits=dict(instructions=2000000, ticks=4000000, wall_ms=10000))


def comparable(status):
    value = copy.deepcopy(status)
    value.pop('id')
    value['host'].pop('checkpoint')
    return value


@unittest.skipUnless(HEADLESS.is_file(), 'Build the headless runner')
class RecorderBranchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.card, self.script = inputs(self.root)
        # P1 presses Run (0x08) from frame 2 to 4 of the script.
        self.script.write_bytes(f'PCE_INPUT 1\n{2*FRAME_TICKS} 8 0 0 0 0\n{4*FRAME_TICKS} 0 0 0 0 0\n'.encode())

    def launch(self, name):
        return session(command(self.root/name, self.card, self.script) + ['--dev-branches', 'on'],
                       self.root/name, name, ENVIRONMENT)

    def test_scripted_recorder_session_branches_without_touching_the_live_route(self):
        for name in ('branched', 'plain'):
            (self.root/name).mkdir()
        with self.launch('branched') as client:
            client.timeout = 90
            client.advance(3, reference=True)
            paused = comparable(client.call('status'))
            first = client.call('save_checkpoint', name='paused.pcec')['checkpoint']
            seed = client.call('branch_seed')['branch']
            results = client.call('branch_batch', handle=seed['handle'],
                                  payload=encode_plans([plan([0]*5), plan([1, 0, 0, 0, 0])], reference=True))['branch']['results']
            self.assertEqual([r['stop'] for r in results], ['complete', 'complete'])
            for result in results:
                self.assertEqual(result['advanced_frames'], 3)
                self.assertGreater(result['fresh_interpreted'], 0)
                client.call('branch_drop', handle=result['handle'])
            for masks in ([0, 1, 0, 0, 0], [0, 0, 0, 0, 32], [256, 0, 0, 0, 0]):
                with self.subTest(masks=masks), self.assertRaisesRegex(DevError, 'PCEHawk recorder branches'):
                    client.call('branch_batch', handle=seed['handle'], payload=encode_plans([plan(masks)], reference=True))
            client.call('branch_drop', handle=seed['handle'])
            self.assertEqual(comparable(client.call('status')), paused)
            again = client.call('save_checkpoint', name='after.pcec')['checkpoint']
            self.assertEqual(first['payload_sha256'], again['payload_sha256'])
            client.advance(4, reference=True)
            branched_end = comparable(client.call('status'))
        with self.launch('plain') as client:
            client.timeout = 90
            client.advance(3, reference=True)
            client.advance(4, reference=True)
            plain_end = comparable(client.call('status'))
        self.assertEqual(branched_end, plain_end)
        self.assertEqual(branched_end['frame'], 7)


    def test_novelty_counts_new_code_once_per_session(self):
        (self.root/'novelty').mkdir()
        with self.launch('novelty') as client:
            client.timeout = 90
            client.advance(3, reference=True)
            seed = client.call('branch_seed')['branch']
            batch = lambda: client.call('branch_batch', handle=seed['handle'], payload=encode_plans(
                [plan([0]*5), plan([1, 0, 0, 0, 0])], reference=True, novelty=True))['branch']['results']
            first = batch()
            # The authored ROM is one BRA loop: one identity, new to this session
            # for every candidate of the first batch (each is measured alone).
            self.assertEqual([r['novelty'] for r in first], [dict(distinct=1, novel=1, unreadable=0, complete=True)]*2)
            with self.assertRaises(DevError):
                client.call('branch_batch', handle=seed['handle'], payload=encode_plans([plan([0, 1, 0, 0, 0])],
                            reference=True, novelty=True))
            second = batch()
            self.assertEqual([r['novelty']['novel'] for r in second], [0, 0])
            self.assertEqual([r['novelty']['distinct'] for r in second], [1, 1])
            plain = client.call('branch_batch', handle=seed['handle'], payload=encode_plans([plan([0]*5)], reference=True))
            self.assertNotIn('novelty', plain['branch']['results'][0])
            for result in first + second + plain['branch']['results']:
                client.call('branch_drop', handle=result['handle'])
            client.call('branch_drop', handle=seed['handle'])


if __name__ == '__main__':
    unittest.main()
