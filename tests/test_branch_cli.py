"""Authored input-only branches through the real paused TCP/checkpoint host."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from test_dev_server_cli import HEADLESS, RunningSandbox
from scripts.dev_client import DevError
from scripts.dev_branches import TCPBranchBackend, encode_plans


def plan(frames=2):
    return dict(id='neutral', steps=[dict(frames=frames, masks=[0]*5)],
        observations=[dict(name='ram', address=0x1F0100, bytes=1)],
        checks=dict(invariants=[], reject=[], terminal=[], goals=[]),
        limits=dict(instructions=1000000, ticks=2000000, wall_ms=5000))


def without_id(value):
    value=copy.deepcopy(value);value.pop('id', None)
    return value


@unittest.skipUnless(HEADLESS.is_file(), 'Build the headless runner')
class BranchCliTests(unittest.TestCase):
    def test_changed_input_rejects_execution_but_still_allows_handle_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            app=RunningSandbox(HEADLESS,root,bios=True,wall_seconds=60,extra_options=[
                '--checkpoint-dir',str(root),'--checkpoint-context','e'*64,
                '--dev-branches','on','--dev-reference','on','--joypad','2',
                '--video-output','continuous'])
            image=root/'authored.bin';original=image.read_bytes()
            try:
                client=app.client;seed=client.call('branch_seed')['branch']
                image.write_bytes(original+b'\0')
                with self.assertRaisesRegex(DevError,'source files changed'):client.call('branch_seed')
                with self.assertRaisesRegex(DevError,'source files changed'):
                    client.call('branch_batch',handle=seed['handle'],payload=encode_plans([plan()],reference=True))
                self.assertEqual(client.call('branch_drop',handle=seed['handle'])['branch']['dropped'],seed['handle'])
            finally:
                image.write_bytes(original);app.close()

    def test_batch_repeat_reference_preserves_live_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            options=['--checkpoint-dir',str(root),'--checkpoint-context','a'*64,
                '--dev-branches','on','--dev-reference','on','--joypad','2',
                '--video-output','continuous','--audio-output','on',
                '--audio-profile','filtered','--audio-rate','48000']
            app=RunningSandbox(HEADLESS,root,bios=True,extra_options=options,wall_seconds=60)
            try:
                client=app.client;client.timeout=90
                client.advance(1)
                client.call('set_input',port=0,mask=32)
                before=without_id(client.call('status'))
                first=client.call('save_checkpoint',name='before.pcec')['checkpoint']
                seeded=client.call('branch_seed')['branch']
                client.call('branch_drop',handle=seeded['handle'])
                bindings=dict(checkpoint_identity=seeded['checkpoint_identity'],seed_core_sha256=seeded['core_sha256'])
                backend=TCPBranchBackend(client,bindings=bindings,reference=True)
                seed=backend.seed()
                plans=[plan(),plan()]
                rows=backend.evaluate(seed,plans)
                self.assertEqual([r['outcome'] for r in rows],['completed']*2)
                for row in rows:
                    self.assertEqual(row['work']['frames'],2)
                    self.assertEqual(row['work']['native'],0)
                    self.assertGreater(row['work']['interpreted'],0)
                    self.assertEqual([s['frame'] for s in row['samples']],[0,1,2])
                self.assertEqual(rows[0]['samples'],rows[1]['samples'])
                self.assertEqual(rows[0]['work'],rows[1]['work'])
                self.assertEqual(rows[0]['evidence']['core_sha256'],rows[1]['evidence']['core_sha256'])
                backend.release([r['handle'] for r in rows])
                backend.release([seed])
                with self.assertRaises(DevError):client.call('branch_drop',handle=seed)
                second=client.call('save_checkpoint',name='after.pcec')['checkpoint']
                self.assertEqual(first['payload_sha256'],second['payload_sha256'])
                self.assertEqual(without_id(client.call('status')),before)
                client.call('quit');stdout,stderr=app.process.communicate(timeout=8)
                self.assertEqual(app.process.returncode,0,stderr)
                final=json.loads(stdout)
                self.assertEqual(final['ticks'],before['ticks'])
            finally:app.close()

    def test_perframe_goal_invariant_and_malformed_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            app=RunningSandbox(HEADLESS,root,bios=True,wall_seconds=60,extra_options=[
                '--checkpoint-dir',str(root),'--checkpoint-context','b'*64,
                '--dev-branches','on','--dev-reference','on','--joypad','2',
                '--video-output','continuous'])
            try:
                client=app.client;client.timeout=90
                before=without_id(client.call('status'))
                seed=client.call('branch_seed')['branch']
                for bad in ('00','50425231','00'*3001):
                    with self.assertRaises(DevError):client.call('branch_batch',handle=seed['handle'],payload=bad)
                p=plan();p['checks']['goals']=[dict(name='ram',op='eq',value=0)]
                result=client.call('branch_batch',handle=seed['handle'],payload=encode_plans([p],reference=True))['branch']['results'][0]
                self.assertEqual(result['stop'],'goal')
                self.assertEqual(result['fresh_interpreted'],0)
                self.assertEqual(len(result['samples']),1)
                client.call('branch_drop',handle=result['handle'])
                p['checks']['goals']=[];p['checks']['invariants']=[dict(name='ram',op='gt',value=0)]
                result=client.call('branch_batch',handle=seed['handle'],payload=encode_plans([p],reference=True))['branch']['results'][0]
                self.assertEqual(result['stop'],'invariant')
                self.assertEqual(result['fresh_interpreted'],0)
                if result['handle'] is not None:client.call('branch_drop',handle=result['handle'])
                client.call('branch_drop',handle=seed['handle'])
                self.assertEqual(without_id(client.call('status')),before)
            finally:app.close()

    def test_disabled_host_refuses_branch_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            app=RunningSandbox(HEADLESS,Path(folder),bios=True)
            try:
                with self.assertRaises(DevError):app.client.call('branch_seed')
            finally:app.close()


if __name__=='__main__':unittest.main()
