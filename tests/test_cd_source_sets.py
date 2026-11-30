"""Source sets that compose System Card boot roots with CD-load declarations."""
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from pcerecomp import cd_loads as cd, declarations as d, prepare, project, source_sets as s
from pcerecomp.emitter import emit_declarations
from pcerecomp.native_catalog import load_native_catalog, SOURCE_SET_PRODUCER_CONTRACT
from tests.test_boot_declarations import document
from tests.test_operand_live import authored
from tests import test_project


class CdSourceSetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bios = self.root/'bios.pce';self.bios.write_bytes(bytes.fromhex('A9 09 60')+bytes(262141))
        self.firmware = self.root/'firmware.json'
        self.firmware.write_text(json.dumps(document(self.bios.read_bytes(), 'system-card', pc=0xE000,
                                                     mpr=[255, 248, 0, 0, 0, 0, 0, 0], offsets=(0, 1))), encoding='utf-8')
        self.map, media, _ = authored(self.root)
        self.cd = cd.declare(self.map, self.root/'declared', **media)
        self.images = dict(bios=self.bios, **media)
        self.rows = [dict(id='firmware', asset='bios', path=self.firmware), dict(id='disc', asset='cd', path=self.cd.path)]
        self.admitted = s.compose_source_set(self.rows, self.root/'set', self.images)

    def test_boot_roots_and_cd_loads_compose_one_source_set(self):
        self.assertEqual([m['asset'] for m in self.admitted.members], ['bios', 'cd'])
        self.assertTrue((self.root/'set'/s.MEMBER_DIR/'disc'/'roots.json').is_file())
        self.assertTrue((self.root/'set'/s.MEMBER_DIR/'disc'/cd.MAP_NAME).is_file())
        compilation = d.load_compilation(self.admitted.path, source_images=self.images)
        self.assertEqual(compilation.counts()['declared_only'], 5)  # One firmware root, four disc roots.
        self.assertEqual(len(compilation.selection()['operand_live_sites']), 3)  # Live sites survive composition.
        self.assertIn('member:declared-sources/disc/cd-load-map.json', self.admitted.artifact_bindings)
        copied = s.copy_source_set(self.admitted.path, self.root/'copy', self.images)
        self.assertEqual((copied.sha256, copied.source_metadata), (self.admitted.sha256, self.admitted.source_metadata))

    def test_member_closure_media_and_roles_refuse(self):
        stray = self.root/'set'/s.MEMBER_DIR/'disc'/'extra.json';stray.write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            d.load_declarations(self.admitted.path, source_images=self.images)
        stray.unlink()
        for images in (dict(bios=self.bios, disc=self.images['disc']), dict(bios=self.bios)):
            with self.subTest(images=sorted(images)), self.assertRaises(ValueError):
                d.load_declarations(self.admitted.path, source_images=images)
        with self.assertRaises(ValueError):  # A CD declaration cannot pose as a boot image member.
            s.compose_source_set([dict(id='disc', asset='bios', path=self.cd.path)], self.root/'wrong', self.images)
        with self.assertRaises(ValueError):  # Nor a boot declaration as a CD member.
            s.compose_source_set([dict(id='firmware', asset='cd', path=self.firmware)], self.root/'wrong2', self.images)

    def test_emission_catalogue_and_super_system_card_consumer(self):
        manifest = emit_declarations(self.admitted.path, None, self.root/'module', source_images=self.images)
        self.assertEqual(len(manifest['operand_live']['sites']), 3)
        load_native_catalog(self.root/'module/module.json', self.admitted.path, source_images=self.images,
                            producer_contract=SOURCE_SET_PRODUCER_CONTRACT)
        fixture = test_project.ConsumerProjectTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        config = tomllib.loads(fixture.text)
        recipe = dict(schema=1, format=prepare.FORMAT, name='bios-and-disc', sdk=dict(revision='0'*40, allow_revision_override=True),
                      module=dict(kind='declared', path=str(self.admitted.path)), boot=dict(mode='system-card-reset', profile='super'),
                      bios=dict(path=str(self.bios)), disc=dict(path=str(self.images['disc'])), toc=dict(path=str(self.images['toc'])),
                      runtime=config['runtime'], limits=config['limits'])
        spec = self.root/'consumer.toml';spec.write_text(prepare._toml(recipe), encoding='utf-8')
        with patch.object(prepare, 'TOOL_ROOT', fixture.tool):
            prepare.prepare_project(spec, self.root/'consumer')
        checked = project.verify(self.root/'consumer/project.toml', allow_revision_override=True)
        manifest = json.loads(Path(checked['files']['module_manifest']).read_text(encoding='utf-8'))
        self.assertEqual(manifest['declared_roots_format'], s.FORMAT)
        self.assertEqual(manifest['declared_instructions'], 5)
        # A consumer whose disc is not the member's media refuses.
        other = self.root/'other.iso';other.write_bytes(self.images['disc'].read_bytes()+bytes(2048))
        recipe['disc'] = dict(path=str(other))
        spec.write_text(prepare._toml(recipe), encoding='utf-8')
        with patch.object(prepare, 'TOOL_ROOT', fixture.tool), self.assertRaises(ValueError):
            prepare.prepare_project(spec, self.root/'refused')


if __name__ == '__main__':
    unittest.main()
