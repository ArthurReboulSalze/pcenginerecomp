"""Authored historical-recorder profile binding and exact own-package restore."""
import copy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from examples.widescreen.workflow import session
from scripts.dev_client import DevError
from test_dev_server_cli import HEADLESS


PROFILE = dict(profile='pcehawk-2.3.1', scope='historical-pcehawk-replay-subset',
               knobs=dict(block_wait_cycles=1, sprite_status=False, vblank_status_master=237,
                          vblank_irq_master=243, irq_poll='retire-boundary', joypad='live-p1-standard2'))


def inputs(root):
    rom = bytearray([0xEA] * 8192)
    rom[:2] = bytes((0x80, 0xFE))  # BRA $E000; authored infinite loop.
    rom[0x1FFE:] = bytes((0, 0xE0))
    card = root / 'authored.pce'
    card.write_bytes(rom)
    script = root / 'released.pcei'
    script.write_bytes(b'PCE_INPUT 1\n')
    return card, script


def command(root, card, script):
    return [str(HEADLESS), '--hucard-reset', 'base', str(card), '1000000', '4000000', 'hybrid',
        '--dev-port', '0', '--dev-start-paused', 'on', '--dev-reference', 'on',
        '--checkpoint-dir', str(root), '--checkpoint-context', 'c' * 64,
        '--input-script', str(script), '--recorder-profile', 'pcehawk-2.3.1',
        '--video-output', 'continuous', '--vdc-access', 'immediate',
        '--joypad', '2', '--multitap', 'on', '--audio-output', 'off', '--wall-seconds', '30']


def comparable(value):
    result = copy.deepcopy(value)
    result.pop('id')
    # This contains source-checkpoint identity and imported/fresh accounting,
    # not guest or saved HOST state. Complete saved bytes are compared below.
    result['host'].pop('checkpoint')
    return result


@unittest.skipUnless(HEADLESS.is_file(), 'Build the headless runner')
class RecorderProfileCliTests(unittest.TestCase):
    def test_unplugged_deck_rejections_are_atomic(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);card,script=inputs(root)
            with session(command(root,card,script),root,'deck',dict(os.environ,
                    SDL_VIDEODRIVER='dummy',SDL_RENDER_DRIVER='software',SDL_AUDIODRIVER='dummy')) as client:
                before=client.call('status');before.pop('id')
                for port,mask in ((1,1),(4,32),(0,256)):
                    with self.subTest(port=port,mask=mask),self.assertRaises(DevError):
                        client.call('set_input',port=port,mask=mask)
                    after=client.call('status');after.pop('id');self.assertEqual(after,before)
                client.call('set_input',port=0,mask=1)
                client.call('clear_input')
                after=client.call('status');after.pop('id');self.assertEqual(after,before)
            script.write_bytes(b'PCE_INPUT 1\n0 0 1 0 0 0\n')
            bad=subprocess.run(command(root,card,script),capture_output=True,text=True,timeout=10,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertNotEqual(bad.returncode,0)
            self.assertIn('unplugged',bad.stderr)
            self.assertNotIn('PCE_DEV_PORT=',bad.stderr)

    def test_exact_profile_checkpoint_suffix_and_hardware_rejection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            card, script = inputs(root)
            argv = command(root, card, script)
            environment = dict(os.environ, SDL_VIDEODRIVER='dummy',
                               SDL_RENDER_DRIVER='software', SDL_AUDIODRIVER='dummy')
            with session(argv, root, 'cold', environment) as client:
                self.assertEqual(client.call('status')['host']['recorder_profile'], PROFILE)
                client.advance(2, reference=True)
                frontier = client.call('status')
                saved = client.call('save_checkpoint', name='frontier.pcec')['checkpoint']
                client.advance(2, reference=True)
                endpoint = client.call('status')
                cold_end = client.call('save_checkpoint', name='cold-end.pcec')['checkpoint']
            with session(argv + ['--checkpoint-load', 'frontier.pcec'], root, 'restored', environment) as client:
                loaded = client.call('status')
                self.assertEqual(loaded['frame'], frontier['frame'])
                self.assertEqual(loaded['ticks'], frontier['ticks'])
                self.assertEqual(loaded['host']['checkpoint']['origin']['sha256'], saved['sha256'])
                client.advance(2, reference=True)
                restored_endpoint = client.call('status')
                restored_end = client.call('save_checkpoint', name='restored-end.pcec')['checkpoint']
                self.assertEqual(comparable(endpoint), comparable(restored_endpoint))
                self.assertEqual(cold_end['payload_sha256'], restored_end['payload_sha256'])
                # Exact envelope, HOST and CORE equality, with no guest normalization.
                self.assertEqual((root / 'cold-end.pcec').read_bytes(),
                                 (root / 'restored-end.pcec').read_bytes())
            hardware = list(argv)
            hardware[hardware.index('--recorder-profile') + 1] = 'hardware'
            refused = subprocess.run(hardware + ['--checkpoint-load', 'frontier.pcec'],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                env=environment, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('identity mismatch', refused.stderr)
            self.assertEqual(refused.stdout, '')

    def test_invalid_profile_and_missing_recorder_requirements_fail_before_guest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            card, script = inputs(root)
            valid = command(root, card, script)
            changes = [('--recorder-profile', 'invented'), ('--vdc-access', 'queued'),
                       ('--joypad', '6'), ('--multitap', 'off'),
                       ('--video-output', 'snapshot'), ('--input-script', None)]
            for flag, value in changes:
                with self.subTest(flag=flag, value=value):
                    argv = list(valid)
                    offset = argv.index(flag)
                    if value is None:
                        del argv[offset:offset + 2]
                    else:
                        argv[offset + 1] = value
                    result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                        text=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('PCE_DEV_PORT=', result.stderr)
                    self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
