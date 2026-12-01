"""Consumer port-renderer sources in descriptors, builds, launches and preparation."""
import hashlib
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from pcerecomp import prepare, project
from tests import test_project

SOURCE = b'#include "pce/desktop_view.hpp"\n#include "view.hpp"\nbool pce::render_desktop_frame(const DesktopFrameInput&,VideoFrame&){return false;}\n'
HEADER = b'#pragma once\n'


def sha(raw): return hashlib.sha256(raw).hexdigest()


class PortRendererTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_project.ConsumerProjectTests('runTest');self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.root, self.descriptor = self.fixture.root, self.fixture.descriptor
        self.renderer = self.root/'renderer';self.renderer.mkdir()
        (self.renderer/'render.cpp').write_bytes(SOURCE);(self.renderer/'view.hpp').write_bytes(HEADER)
        self.section = ('\n[port_renderer]\nsource = { path = "renderer/render.cpp", sha256 = "' + sha(SOURCE) + '" }\n'
                        '[port_renderer.headers]\nh000 = { path = "renderer/view.hpp", sha256 = "' + sha(HEADER) + '" }\n')
        self.descriptor.write_text(self.fixture.text + self.section, encoding='utf-8')

    def verify(self):
        return project.verify(self.descriptor, allow_revision_override=True)

    def test_descriptor_binds_a_closed_renderer_directory(self):
        checked = self.verify()
        self.assertEqual(checked['files']['port_renderer_source'], (self.renderer/'render.cpp').resolve())
        self.assertIn('port_renderer_header:h000', checked['files'])
        self.descriptor.write_text(self.fixture.text, encoding='utf-8')
        self.assertNotEqual(project._binding(self.verify()), project._binding(checked))

    def test_renderer_refusals(self):
        stray = self.renderer/'notes.txt'
        stray.write_text('x', encoding='utf-8')
        with self.assertRaises(ValueError):self.verify()
        stray.unlink()
        for text in (self.section.replace(sha(SOURCE), '0'*64), self.section.replace('h000', 'h001'),
                     self.section.replace('renderer/render.cpp', 'renderer/view.hpp'),
                     self.section.replace('[port_renderer.headers]\nh000 = { path = "renderer/view.hpp", sha256 = "' + sha(HEADER) + '" }\n', '')):
            with self.subTest(text=text[-90:]):
                self.descriptor.write_text(self.fixture.text + text, encoding='utf-8')
                with self.assertRaises(ValueError):self.verify()

    def test_only_desktop_builds_compile_the_renderer(self):
        checked = self.verify()
        for desktop in (True, False):
            with self.subTest(desktop=desktop), tempfile.TemporaryDirectory() as build:
                with patch.object(project.subprocess, 'run') as configure:  # The wrapper text is the contract.
                    project._configure_build(checked, Path(build), generator=None, desktop=desktop, cmake_args=[])
                configure.assert_called_once()
                wrapper = (Path(build)/'source/CMakeLists.txt').read_text(encoding='utf-8')
                self.assertEqual('PORT_RENDERER' in wrapper, desktop)

    def test_port_view_requires_a_desktop_build_and_a_renderer(self):
        self.assertEqual(project._presentation_args(dict(desktop=True), dict(port_view='16:9'), renderer=True),
                         ['--port-view', '16:9'])
        for built, options, renderer in ((dict(desktop=True), dict(port_view='16:9'), False),
                                         (dict(desktop=False), dict(port_view='16:9'), True),
                                         (dict(desktop=True), dict(port_view='32:9'), True)):
            with self.subTest(options=options, renderer=renderer), self.assertRaises(ValueError):
                project._presentation_args(built, options, renderer=renderer)

    def test_preparation_copies_the_renderer_into_the_consumer(self):
        config = tomllib.loads(self.fixture.text)
        recipe = dict(schema=1, format=prepare.FORMAT, name='renderer-port', sdk=dict(revision='0'*40, allow_revision_override=True),
                      module=dict(kind='capture', path=str(self.root/'capture.json')), payload=config['payload'],
                      runtime=config['runtime'], limits=config['limits'],
                      port_renderer=dict(source=str(self.renderer/'render.cpp'), headers=[str(self.renderer/'view.hpp')]))
        recipe['payload']['path'] = str(self.root/'program.bin')
        from tests.test_capture import capture, observation
        import json
        (self.root/'capture.json').write_text(json.dumps(capture([observation(0x4000, (0xA9, 0x42))])), encoding='utf-8')
        spec = self.root/'recipe.toml';spec.write_text(prepare._toml(recipe), encoding='utf-8')
        with patch.object(prepare, 'TOOL_ROOT', self.fixture.tool):
            prepare.prepare_project(spec, self.root/'consumer')
        checked = project.verify(self.root/'consumer/project.toml', allow_revision_override=True)
        self.assertEqual(checked['files']['port_renderer_source'].read_bytes(), SOURCE)
        self.assertTrue(checked['files']['port_renderer_source'].is_relative_to((self.root/'consumer/port-renderer').resolve()))
        self.assertNotIn('settings', checked['config']['port_renderer'])
        # #155: declared settings and files travel from the recipe into the descriptor.
        recipe['port_renderer'].update(settings=dict(hd=dict(min=0, max=1, default=1)), files=['art'])
        spec.write_text(prepare._toml(recipe), encoding='utf-8')
        with patch.object(prepare, 'TOOL_ROOT', self.fixture.tool):
            prepare.prepare_project(spec, self.root/'consumer-settings')
        checked = project.verify(self.root/'consumer-settings/project.toml', allow_revision_override=True)
        self.assertEqual(checked['config']['port_renderer']['settings'], dict(hd=dict(min=0, max=1, default=1)))
        self.assertEqual(checked['config']['port_renderer']['files'], ['art'])
        recipe['port_renderer']['settings'] = dict(hd=dict(min=0, max=1, default=2))
        spec.write_text(prepare._toml(recipe), encoding='utf-8')
        with patch.object(prepare, 'TOOL_ROOT', self.fixture.tool), self.assertRaises(ValueError):
            prepare.prepare_project(spec, self.root/'consumer-bad')


SETTINGS = ('[port_renderer.settings]\nhd = { min = 0, max = 1, default = 0 }\n'
            'strength = { min = -5, max = 100, default = 40 }\n')


class PortRendererSettingsTests(unittest.TestCase):
    """#155: declared renderer settings, validated at launch."""
    setUp = PortRendererTests.setUp
    verify = PortRendererTests.verify

    def test_descriptor_declares_settings_and_files(self):
        self.descriptor.write_text(self.fixture.text + self.section.replace('[port_renderer.headers]', 'files = ["art"]\n[port_renderer.headers]')
                                   + SETTINGS, encoding='utf-8')
        entry = self.verify()['config']['port_renderer']
        self.assertEqual(entry['files'], ['art'])
        self.assertEqual(entry['settings']['strength'], dict(min=-5, max=100, default=40))

    def test_declaration_refusals(self):
        from pcerecomp.port_renderer import declaration
        for entry in (dict(settings={'HD': dict(min=0, max=1, default=0)}),
                      dict(settings={'hd': dict(min=0, max=1, default=2)}),
                      dict(settings={'hd': dict(min=1, max=0, default=0)}),
                      dict(settings={'hd': dict(min=0, max=1, default=True)}),
                      dict(settings={'hd': dict(min=0, max=1)}),
                      dict(settings={'hd': dict(min=0, max=1, default=0, extra=1)}),
                      dict(settings={f's{n}': dict(min=0, max=1, default=0) for n in range(33)}),
                      dict(files=['a'] * 2), dict(files=['9a']), dict(files=[f'f{n}' for n in range(17)]),
                      dict(files=['hd'], settings={'hd': dict(min=0, max=1, default=0)}), dict(files='art')):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                declaration(entry)
        self.descriptor.write_text(self.fixture.text + self.section + '[port_renderer.settings]\nhd = { min = 0, max = 1, default = 3 }\n',
                                   encoding='utf-8')
        with self.assertRaises(ValueError):
            self.verify()

    def test_launch_passes_every_declared_setting(self):
        entry = dict(source={}, settings=dict(hd=dict(min=0, max=1, default=0), strength=dict(min=-5, max=100, default=40)),
                     files=['art'])
        art = self.root/'art.pack';art.write_bytes(b'x')
        args = project._presentation_args(dict(desktop=True), dict(port_view='16:9'), renderer=entry)
        self.assertEqual(args, ['--port-view', '16:9', '--port-setting', 'hd=0', '--port-setting', 'strength=40'])
        args = project._presentation_args(dict(desktop=True), dict(port_view='auto', port_settings=dict(strength=-5, hd=1),
                                                                   port_files=dict(art=str(art))), renderer=entry)
        self.assertEqual(args, ['--port-view', 'auto', '--port-setting', 'hd=1', '--port-setting', 'strength=-5',
                                '--port-file', f'art={art.resolve()}'])
        # A renderer without declarations still launches, and guest view passes nothing.
        self.assertEqual(project._presentation_args(dict(desktop=True), dict(port_view='4:3'), renderer=True), ['--port-view', '4:3'])
        self.assertEqual(project._presentation_args(dict(desktop=True), dict(port_view='guest'), renderer=entry), ['--port-view', 'guest'])

    def test_vsync_and_present_rate(self):
        args = project._presentation_args(dict(desktop=True), dict(vsync=True), renderer=False)
        self.assertEqual(args, ['--vsync', 'on'])
        args = project._presentation_args(dict(desktop=True), dict(port_view='16:9', present_rate='display', vsync=False),
                                          renderer=True)
        self.assertEqual(args, ['--port-view', '16:9', '--vsync', 'off', '--present-rate', 'display'])
        for options, renderer in ((dict(present_rate='display'), True), (dict(port_view='guest', present_rate='display'), True),
                                  (dict(present_rate='120hz'), False), (dict(vsync='on'), False),
                                  (dict(port_view='16:9', present_rate='display'), False)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                project._presentation_args(dict(desktop=True), options, renderer=renderer)
        with self.assertRaises(ValueError):
            project._presentation_args(dict(desktop=False), dict(vsync=True), renderer=False)

    def test_launch_refusals(self):
        entry = dict(source={}, settings=dict(hd=dict(min=0, max=1, default=0)), files=['art'])
        directory = self.root/'folder';directory.mkdir()
        for options in (dict(port_view='16:9', port_settings=dict(hd=2)),
                        dict(port_view='16:9', port_settings=dict(hd=True)),
                        dict(port_view='16:9', port_settings=dict(other=1)),
                        dict(port_view='16:9', port_files=dict(other=str(directory))),
                        dict(port_view='16:9', port_files=dict(art=str(directory))),
                        dict(port_view='16:9', port_files=dict(art=str(self.root/'missing.pack'))),
                        dict(port_view='16:9', port_settings=[('hd', 1)]),
                        dict(port_view='guest', port_settings=dict(hd=1)),
                        dict(port_settings=dict(hd=1)), dict(port_files=dict(art=str(directory)))):
            with self.subTest(options=options), self.assertRaises((ValueError, OSError)):
                project._presentation_args(dict(desktop=True), options, renderer=entry)


if __name__ == '__main__':
    unittest.main()
