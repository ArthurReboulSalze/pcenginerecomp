"""Player-side CD-load setup: numbers-only profiles, player media, no discovery."""
from contextlib import contextmanager
import copy
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from pcerecomp import cd_loads as cd, port_setup, prepare, project
from tests import test_project
from tests.test_cd_loads import fixture


class CdLoadPortSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.consumer = test_project.ConsumerProjectTests();self.consumer.setUp();self.addCleanup(self.consumer.doCleanups)
        # A kit's SDK is an exported Git-free snapshot carrying its own pin.
        identity = project.source_identity(self.consumer.tool)
        if identity['revision'] is None:
            (self.consumer.tool/'pce-sdk.json').write_text(json.dumps(dict(
                format='pce-exported-sdk-1', schema=1, revision='0'*40, source_sha256=identity['source_sha256'],
                source_files=identity['source_files'])), encoding='utf-8')
        _, self.images, self.map = fixture(self.root)
        self.images['payload'] = self.consumer.root/'program.bin'
        config = tomllib.loads(self.consumer.text)
        payload = {key: value for key, value in config['payload'].items() if key not in ('path', 'sha256')}
        recipe = dict(schema=1, format=prepare.FORMAT, name='offline-cd', module=dict(port_setup.CD_LOADS_MODULE),
                      payload=dict(path='$payload', **payload), runtime=config['runtime'], limits=config['limits'],
                      disc=dict(path='$disc'), toc=dict(path='$toc'))
        self.profile = dict(format=port_setup.FORMAT, schema=1, recipe=recipe, cd_loads=dict(map=self.map),
                            assets=dict(disc=[self.map['media']['image_sha256']], toc=[self.map['media']['toc_sha256']],
                                        payload=[project.sha256(self.images['payload'])]))

    def write_profile(self, value=None):
        path = self.root/'profile.json'
        path.write_text(json.dumps(self.profile if value is None else value), encoding='utf-8')
        return path

    def test_numeric_profile_is_admitted_and_byte_fields_refuse(self):
        self.assertEqual(port_setup.profile(self.profile), self.profile)
        cases = []
        bad = copy.deepcopy(self.profile);bad['cd_loads']['map']['media']['toc_sha256'] = '0'*64;cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['assets'].pop('toc');bad['recipe'].pop('toc');cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['cd_loads']['analysis'] = {};cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['cd_loads']['map']['groups'][0]['data'] = [169, 66];cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['assets']['libchdr'] = ['1'*64];bad['recipe']['libchdr'] = dict(path='$libchdr');cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['recipe']['module'] = dict(kind='cd-loads', path='elsewhere.json');cases.append(bad)
        bad = copy.deepcopy(self.profile);bad['route'] = [dict(frames=1, buttons=0)];cases.append(bad)
        for value in cases:
            with self.subTest(value=json.dumps(value)[-160:]), self.assertRaises(ValueError):
                port_setup.profile(value)
        for value in ({'thunks': [{'body': 'a942'}]}, {'x': {'identities': [[0, [0]*8, [1]]]}}, {'raw': 'AA=='}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                port_setup._numbers_only(value)
        port_setup._numbers_only({'limits': {'instructions': 10000}})  # A count is not bytes.

    @contextmanager
    def no_compiler(self):
        built = []
        @contextmanager
        def environment(root):yield []
        def build(descriptor, build_dir, **options):
            built.append(Path(descriptor));return dict(schema=1, built=False)
        with patch.object(port_setup, 'compiler_environment', environment), patch.object(project, 'build', build), \
                patch.object(prepare, 'TOOL_ROOT', self.consumer.tool), \
                patch.object(port_setup, 'sweep', side_effect=AssertionError('CD-load setup ran discovery')), \
                patch.object(port_setup, 'consumer_session', side_effect=AssertionError('CD-load setup ran the guest')):
            yield built

    def setup(self, name):
        return port_setup.setup_port(self.write_profile(), dict(self.images), self.root/name, self.root/'toolchain')

    def test_setup_declares_from_player_media_without_discovery_and_is_deterministic(self):
        with self.no_compiler() as built:
            first = self.setup('first')
            second = self.setup('second')
        self.assertTrue(first['passed'] and first['compiled']);self.assertFalse(first['discovery_executed'])
        self.assertEqual(first['module'], second['module'])
        self.assertEqual(first['declarations_sha256'], second['declarations_sha256'])
        self.assertEqual(built, [self.root/'first/native/project.toml', self.root/'second/native/project.toml'])
        self.assertEqual((self.root/'first'/port_setup.CD_LOAD_MAP).read_bytes(), port_setup.canonical_map(self.map))
        self.assertEqual(json.loads((self.root/'first/setup.json').read_bytes())['module'], first['module'])
        # A developer build from the same canonical map bytes publishes the same digests.
        developer = self.root/'developer';developer.mkdir()
        (developer/'map.json').write_bytes(port_setup.canonical_map(self.map))
        admitted = cd.declare(developer/'map.json', developer/'declared', disc=self.images['disc'], toc=self.images['toc'])
        self.assertEqual(admitted.sha256, first['declarations_sha256'])
        recipe = copy.deepcopy(self.profile['recipe'])
        recipe['module'] = dict(kind='cd-loads', path=str(admitted.path))
        for key in ('payload', 'disc', 'toc'):
            recipe[key]['path'] = str(self.images[key])
        (developer/'consumer.toml').write_text(prepare._toml(recipe), encoding='utf-8', newline='\n')
        with patch.object(prepare, 'TOOL_ROOT', self.consumer.tool):
            prepare.prepare_project(developer/'consumer.toml', developer/'consumer')
        self.assertEqual({name: project.sha256(developer/'consumer/module'/name) for name in ('module.cpp', 'module.json')},
                         first['module'])
        self.assertNotIn(b'\r\n', (self.root/'first/native/module/module.json').read_bytes())

    def combined(self):
        """System Card boot roots for 300 authored one-byte instructions, beyond the old 256-root bound."""
        bios = self.root/'bios.pce';bios.write_bytes(bytes([0xEA])*300+bytes(262144-300))
        self.images['bios'] = bios;self.images.pop('payload')
        profile = copy.deepcopy(self.profile)
        recipe = profile['recipe'];recipe.pop('payload')
        recipe.update(module=dict(port_setup.SOURCE_SET_MODULE), boot=dict(mode='system-card-reset', profile='super'),
                      bios=dict(path='$bios'))
        profile['assets'].pop('payload');profile['assets']['bios'] = [project.sha256(bios)]
        profile['bootstrap'] = dict(format='pce-declared-boot-roots-1', schema=1, kind='declared', execution_evidence=False,
            image=dict(kind='system-card', profile='super', sha256=project.sha256(bios)),
            roots=[dict(pc=0xE000+i, mpr=[255, 248, 0, 0, 0, 0, 0, 0], selector=0, source_offsets=[i]) for i in range(300)])
        return profile

    def test_combined_profile_composes_player_bios_roots_with_the_disc_map(self):
        self.profile = self.combined()
        self.assertEqual(port_setup.profile(self.profile), self.profile)
        for mutate in (lambda p: p['bootstrap']['image'].update(profile='standard'),
                       lambda p: p['bootstrap']['image'].update(sha256='0'*64),
                       lambda p: p['recipe'].update(module=dict(port_setup.CD_LOADS_MODULE)),
                       lambda p: p['bootstrap']['roots'][0].update(data=[0xEA])):
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.profile);mutate(bad);port_setup.profile(bad)
        with self.no_compiler():
            first = self.setup('first')
            second = self.setup('second')
        self.assertTrue(first['boot_roots']);self.assertFalse(first['discovery_executed'])
        self.assertEqual(first['module'], second['module'])
        manifest = json.loads((self.root/'first/native/module/module.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['declared_roots_format'], 'pce-declared-source-set-1')
        self.assertEqual(manifest['declared_instructions'], 300+4)

    def test_unrecognized_player_media_writes_nothing(self):
        other = self.root/'other.iso';other.write_bytes(self.images['disc'].read_bytes()+bytes(2048))
        with self.no_compiler(), self.assertRaisesRegex(ValueError, 'Unrecognized disc'):
            port_setup.setup_port(self.write_profile(), dict(self.images, disc=other), self.root/'refused', self.root/'toolchain')
        self.assertFalse((self.root/'refused').exists())


if __name__ == '__main__':
    unittest.main()
