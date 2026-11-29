"""Authored recorder-profile selection, recipe application and divergence summaries.

No retail movie, ROM or emulator state: every movie, cartridge and evidence
stream here is synthetic.
"""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
import zipfile

from pcerecomp import prepare, replay_compare as rc, replay_inputs as replay, tas_setup
from pcerecomp.abi import ABI

SYNC = {'o': {'$type': 'BizHawk.Emulation.Cores.PCEngine.PCEngine+PCESyncSettings, BizHawk.Emulation.Cores',
              'Port1': 1, 'Port2': 0, 'Port3': 0, 'Port4': 0, 'Port5': 0}}


class TasSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        image = bytearray([0xEA]*8192); image[8190:] = b'\x00\xE0'
        self.card = self.root/'authored.pce'; self.card.write_bytes(image)

    def recording(self, *, header=None, sync=SYNC, name='movie'):
        fields = dict(MovieVersion='BizHawk v2.0.0', Platform='PCE', Core='PCEHawk',
                      emuVersion='Version 2.3.1', SHA1=hashlib.sha1(self.card.read_bytes()).hexdigest())
        fields.update(header or {})
        fields = {k: v for k, v in fields.items() if v is not None}
        log = ('[Input]\nLogKey:#Power|Reset|#P1 Up|P1 Down|P1 Left|P1 Right|P1 Select|P1 Run|P1 B2|P1 B1|\n'
               '|..|........|\n|..|U...s..1|\n|..|...R.R2.|\n[/Input]\n')
        members = {'Header.txt': ''.join(k+' '+v+'\n' for k, v in fields.items()).encode(),
                   'Input Log.txt': log.encode()}
        if sync is not None:
            members['SyncSettings.json'] = json.dumps(sync).encode()
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for member, data in members.items():
                archive.writestr(member, data)
        movie = self.root/(name+'.bk2'); movie.write_bytes(stream.getvalue())
        path = self.root/(name+'.json')
        replay.write_recording(replay.import_bk2(movie, self.card), path)
        return path

    def recipe(self, **changes):
        capture = self.root/'capture.json'
        capture.write_text(json.dumps(dict(schema=1, runtime_abi=ABI, capacity=16, dropped_instructions=0,
            unreadable_instructions=0, retired_instructions=1, complete=True,
            observations=[dict(pc=0xE000, mpr=[0]*8, physical=[0], data=[0xEA], native_hits=0,
                               interpreted_hits=1)])), encoding='utf-8')
        spec = dict(schema=1, format=prepare.FORMAT, name='authored-tas',
            module=dict(kind='capture', path=capture.name),
            boot=dict(mode='hucard-reset', profile='base', header='none', encoding='linear'),
            cartridge=dict(path=self.card.name),
            runtime=dict(tier='native', video='snapshot', cd_unknown_status='fault',
                         joypad=2, region='usa', multitap='off', audio='off'),
            limits=dict(steps=1000000, ticks=10*tas_setup.PCEHAWK_FRAME_TICKS, wall_seconds=60))
        spec.update(changes)
        path = self.root/'recipe.toml'
        path.write_text(prepare._toml(spec), encoding='utf-8', newline='\n')
        return path

    def test_profile_names_the_complete_recorder_contract(self):
        chosen = tas_setup.select_profile(replay.load_recording(self.recording(), self.card))
        self.assertEqual(chosen['profile'], 'pcehawk-2.3.1')
        self.assertEqual(chosen['runtime'], dict(recorder_profile='pcehawk-2.3.1', video='continuous',
                                                 vdc_access='immediate', joypad=2, multitap='on'))
        self.assertEqual(chosen['frame_ticks'], 263*1365)
        self.assertEqual(chosen['movie_ticks'], 3*263*1365)
        self.assertEqual(chosen['boot_mode'], 'hucard-reset')
        self.assertEqual(chosen['notes'], [])
        self.assertTrue(chosen['unmodeled'])

    def test_missing_sync_settings_assume_defaults_and_say_so(self):
        chosen = tas_setup.select_profile(replay.load_recording(self.recording(sync=None), self.card))
        self.assertEqual(len(chosen['notes']), 1)
        self.assertIn('assuming PCEHawk defaults', chosen['notes'][0])

    def test_unmodeled_recorders_and_settings_refuse(self):
        cases = {
            'turbonyma': dict(header=dict(Core='TurboNyma')),
            'no-core': dict(header=dict(Core=None)),
            'other-version': dict(header=dict(emuVersion='Version 2.4.0')),
            'second-pad': dict(sync={'o': dict(SYNC['o'], Port2=1)}),
            'non-standard-pad': dict(sync={'o': dict(SYNC['o'], Port1=2)}),
            'extra-setting': dict(sync={'o': dict(SYNC['o'], ArcadeCardRewindHack=True)}),
            'foreign-settings': dict(sync={'o': dict(SYNC['o'], **{'$type': 'BizHawk.Other+Settings, X'})}),
            'unstructured': dict(sync={'authored': True}),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                value = replay.load_recording(self.recording(name=name, **change), self.card)
                with self.assertRaises(tas_setup.Refusal):
                    tas_setup.select_profile(value)
        native = replay.make_recording(self.card, [dict(frames=3, masks=[0])])
        with self.assertRaises(tas_setup.Refusal):
            tas_setup.select_profile(native)

    def test_apply_writes_a_new_admitted_recipe_and_exact_script(self):
        recipe = self.recipe(); original = recipe.read_bytes()
        output = self.root/'recorded.toml'; script = self.root/'movie.pcei'
        result = tas_setup.apply(self.recording(), self.card, recipe, output, script)
        self.assertEqual(recipe.read_bytes(), original)
        expected = self.root/'expected.pcei'
        replay.write_tick_script(replay.load_recording(self.root/'movie.json'), expected,
                                 frame_ticks=tas_setup.PCEHAWK_FRAME_TICKS)
        self.assertEqual(script.read_bytes(), expected.read_bytes())
        spec = tomllib.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(spec['runtime']['recorder_profile'], 'pcehawk-2.3.1')
        self.assertEqual((spec['runtime']['video'], spec['runtime']['multitap'], spec['runtime']['vdc_access']),
                         ('continuous', 'on', 'immediate'))
        self.assertEqual(spec['input_script'], dict(path='movie.pcei',
                         sha256=hashlib.sha256(script.read_bytes()).hexdigest()))
        self.assertEqual(result['recipe'], str(output))
        prepared = prepare.prepare_project(output, self.root/'prepared')
        self.assertTrue(prepared['prepared'])
        with self.assertRaises(FileExistsError):
            tas_setup.apply(self.root/'movie.json', self.card, recipe, output, self.root/'other.pcei')
        self.assertFalse((self.root/'other.pcei').exists())

    def test_apply_refuses_mismatched_or_unsafe_recipes_without_output(self):
        recording = self.recording()
        other = self.root/'other.pce'; other.write_bytes(b'\x60'*8190 + b'\x00\xE0')
        script_file = self.root/'existing.pcei'; script_file.write_bytes(b'PCE_INPUT 1\n')
        cases = {
            'wrong-cartridge': (dict(cartridge=dict(path=other.name)), tas_setup.Refusal),
            'too-few-ticks': (dict(limits=dict(steps=1, ticks=1, wall_seconds=1)), tas_setup.Refusal),
            'already-scripted': (dict(input_script=dict(path=script_file.name)), tas_setup.Refusal),
        }
        for name, (change, error) in cases.items():
            with self.subTest(case=name):
                recipe = self.recipe(**change)
                with self.assertRaises(error):
                    tas_setup.apply(recording, self.card, recipe, self.root/(name+'.toml'), self.root/(name+'.pcei'))
                self.assertFalse((self.root/(name+'.toml')).exists())
                self.assertFalse((self.root/(name+'.pcei')).exists())
        elsewhere = self.root/'elsewhere'; elsewhere.mkdir()
        with self.assertRaises(ValueError):
            tas_setup.apply(recording, self.card, self.recipe(), elsewhere/'r.toml', elsewhere/'s.pcei')
        self.assertFalse((elsewhere/'s.pcei').exists())

    def evidence(self, name, values):
        manifest = dict(kind='manifest', format=rc.FORMAT, schema=1,
            identity=dict(source_sha256='1'*64, movie_sha256='2'*64, recording_sha256='3'*64),
            profile=dict(id='authored-'+name, description='Authored producer', core_sha256='4'*64, settings_sha256='5'*64),
            phase=dict(id='authored-after-frame-v1', description='Same authored boundary', qualification_sha256='6'*64),
            domains=[dict(name='wram', bytes=2, description='Two authored RAM bytes', origin='Synthetic')],
            first_frame=0, frame_count=len(values))
        return rc.write_evidence(self.root/name, manifest,
                                 (dict(frame=n, blocks={'wram': raw}) for n, raw in enumerate(values)))

    def test_locate_reports_first_lasting_divergence(self):
        same = [bytes([n, 0]) for n in range(30)]
        self.assertTrue(tas_setup.locate(self.evidence('a', same), self.evidence('b', same))['passed'])
        drifted = same[:5] + [bytes([n, 1]) for n in range(5, 30)]
        summary = tas_setup.locate(self.evidence('c', same), self.evidence('d', drifted), sustained_frames=10)
        self.assertFalse(summary['passed'])
        self.assertEqual(summary['first_difference']['frame'], 5)
        self.assertIn('frame 5 in wram', summary['verdict'])
        self.assertIn('persists for 25 frames', summary['verdict'])
        blip = same[:5] + [bytes([5, 1])] + same[6:]
        summary = tas_setup.locate(self.evidence('e', same), self.evidence('f', blip), sustained_frames=10)
        self.assertIn('does not persist', summary['verdict'])

    def test_cli_exit_codes_separate_refusal_from_invalid_input(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = tas_setup.main(list(map(str, argv)))
            return code, out.getvalue(), err.getvalue()
        code, out, _ = run('profile', self.recording(), '--rom', self.card)
        self.assertEqual(code, 0); self.assertEqual(json.loads(out)['profile'], 'pcehawk-2.3.1')
        code, _, err = run('profile', self.recording(name='nyma', header=dict(Core='TurboNyma')))
        self.assertEqual(code, 3); self.assertIn('refused', json.loads(err))
        code, _, err = run('profile', self.root/'missing.json')
        self.assertEqual(code, 2); self.assertIn('error', json.loads(err))


if __name__ == '__main__':
    unittest.main()
