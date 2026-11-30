"""Opt-in System Card routine replacement admission; authored files only."""
import hashlib
from pathlib import Path
import re
import unittest

from pcerecomp import card_data, project
import test_project as fixtures

ROOT = Path(__file__).resolve().parents[1]


def authored_boot_state(bios_sha256, card_data_sha256, disc_sha256=''):
    """PCEBOOT1 v1 as runtime/src/boot_state.cpp writes it, with an authored core."""
    body = bytearray(b'PCEBOOT1') + (1).to_bytes(4, 'little')
    for text in (bios_sha256, card_data_sha256, disc_sha256):
        body += len(text).to_bytes(2, 'little') + text.encode()
    core = b'authored core'
    body += (0x4000).to_bytes(2, 'little') + bytes(range(8)) + (1234).to_bytes(8, 'little')
    body += len(core).to_bytes(8, 'little') + core
    return bytes(body) + hashlib.sha256(body).hexdigest().encode()


SECTION = '\n[firmware_services]\ncard = "super-3.0"\nservices = ["ma_mul8u", "ex_dspon"]\n'


class FirmwareServiceAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ConsumerProjectTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root, self.descriptor = self.fixture.root, self.fixture.descriptor
        self.plain = self.fixture.reset_descriptor('super')
        self.declared = self.plain + SECTION
        self.descriptor.write_text(self.declared)

    def verify(self):
        return project.verify(self.descriptor, allow_revision_override=True)

    def test_python_names_follow_the_runtime_table_order(self):
        source = (ROOT/'runtime/src/firmware_services.cpp').read_text(encoding='utf-8')
        table = source[source.index('table{{'):source.index('}};')]
        self.assertEqual(tuple(re.findall(r'\{"([a-z0-9_]+)",0xE[0-9A-F]{3}\}', table)), project.FIRMWARE_SERVICES)
        header = (ROOT/'runtime/include/pce/firmware_services.hpp').read_text(encoding='utf-8')
        self.assertIn(f'firmware_service_count={len(project.FIRMWARE_SERVICES)};', header)

    def test_declared_services_are_forwarded_once_and_bind_checkpoints(self):
        declared = self.verify()
        command = project.command_for(declared, Path('runner'))
        self.assertEqual(command.count('--firmware-services'), 1)
        self.assertEqual(command[command.index('--firmware-services')+1], 'ma_mul8u,ex_dspon')
        self.assertNotIn('--firmware-verify', command)
        verify = project.command_for(declared, Path('runner'), firmware_verify=self.root/'verify.jsonl')
        self.assertEqual(verify[verify.index('--firmware-verify')+1], str((self.root/'verify.jsonl').resolve()))
        self.descriptor.write_text(self.plain)
        plain = self.verify()
        self.assertNotIn('--firmware-services', project.command_for(plain, Path('runner')))
        self.assertNotEqual(project.checkpoint_context(declared), project.checkpoint_context(plain))
        with self.assertRaises(ValueError):
            project.command_for(plain, Path('runner'), firmware_verify=self.root/'verify.jsonl')

    def test_section_requires_known_distinct_services_on_a_super_reset(self):
        cases = [self.declared.replace('"super-3.0"', '"standard-2.0"'),
                 self.declared.replace('["ma_mul8u", "ex_dspon"]', '[]'),
                 self.declared.replace('["ma_mul8u", "ex_dspon"]', '["ma_mul8u", "ma_mul8u"]'),
                 self.declared.replace('["ma_mul8u", "ex_dspon"]', '["no_such_service"]'),
                 self.declared.replace('["ma_mul8u", "ex_dspon"]', '"ma_mul8u"'),
                 self.declared.replace('["ma_mul8u", "ex_dspon"]', '["ma_mul8u", 3]'),
                 self.declared + 'extra = true\n',
                 self.declared.replace('card = "super-3.0"\n', ''),
                 self.fixture.reset_descriptor('standard') + SECTION]
        for text in cases:
            with self.subTest(text=text[-120:]):
                self.descriptor.write_text(text)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_payload_sandbox_accepts_services_only_with_the_card_mapped(self):
        bios = self.root/'authored.pce'
        bios.write_bytes(bytes(262144))
        with_card = (self.fixture.text + '\n[bios]\npath = "authored.pce"\n'
                     + f'sha256 = "{project.sha256(bios)}"\n' + SECTION)
        self.descriptor.write_text(with_card)
        self.assertIn('--firmware-services', project.command_for(self.verify(), Path('runner')))
        self.descriptor.write_text(self.fixture.text + SECTION)
        with self.assertRaises(ValueError):
            self.verify()

    def test_card_data_stands_in_for_bios_only_in_a_sandbox_with_services(self):
        data = self.root/'card-data.bin'
        data.write_bytes(bytes(card_data.CARD_DATA_SIZE))  # Authored stand-in, not card bytes.
        entry = f'\n[card_data]\npath = "card-data.bin"\nsha256 = "{project.sha256(data)}"\n'
        self.descriptor.write_text(self.fixture.text + entry + SECTION)
        declared = self.verify()
        command = project.command_for(declared, Path('runner'))
        self.assertEqual(command[command.index('--card-data')+1], str(data.resolve()))
        self.assertNotIn('--bios', command)
        with self.assertRaises(ValueError):  # Nothing real to compare against.
            project.command_for(declared, Path('runner'), firmware_verify=self.root/'verify.jsonl')
        bios = self.root/'authored.pce'
        bios.write_bytes(bytes(262144))
        both = f'\n[bios]\npath = "authored.pce"\nsha256 = "{project.sha256(bios)}"\n'
        short = self.root/'short.bin'
        short.write_bytes(bytes(8192))
        for text in (self.fixture.text + entry,                                  # no services
                     self.fixture.text + entry + both + SECTION,                 # both card sources
                     self.plain + entry + SECTION,                                    # reset boot
                     self.fixture.text + entry.replace('card-data.bin', 'short.bin')
                     .replace(project.sha256(data), project.sha256(short)) + SECTION):  # wrong size
            with self.subTest(text=text[-160:]):
                self.descriptor.write_text(text)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_boot_state_is_captured_from_a_super_reset_and_starts_a_card_data_boot(self):
        capture = project.command_for(self.verify(), Path('runner'), boot_state_out=self.root/'boot.pceboot')
        self.assertEqual(capture[capture.index('--boot-state-out')+1], str((self.root/'boot.pceboot').resolve()))
        self.descriptor.write_text(self.fixture.reset_descriptor('standard') + SECTION.replace('ma_mul8u', 'ex_getver'))
        with self.assertRaises(ValueError):  # Not the Super card.
            self.verify()
        boot_state, data = self.root/'boot.pceboot', self.root/'card-data.bin'
        boot_state.write_bytes(b'authored stand-in')
        data.write_bytes(bytes(card_data.CARD_DATA_SIZE))
        assets = (f'\n[boot_state]\npath = "boot.pceboot"\nsha256 = "{project.sha256(boot_state)}"\n'
                  f'\n[card_data]\npath = "card-data.bin"\nsha256 = "{project.sha256(data)}"\n')
        prefix, bios = self.plain.split('\n[bios]\n', 1)
        card_boot = prefix.replace('mode = "system-card-reset"', 'mode = "card-data-boot"') + assets + SECTION
        self.descriptor.write_text(card_boot)
        command = project.command_for(self.verify(), Path('runner'))
        self.assertEqual(command[1:4], ['--card-data-boot', str(boot_state.resolve()), str(data.resolve())])
        self.assertNotIn('--card-data', command[4:]); self.assertNotIn('--boot-state', command[4:])
        with self.assertRaises(ValueError):  # A card-data boot has no BIOS to capture from.
            project.command_for(self.verify(), Path('runner'), boot_state_out=self.root/'again.pceboot')
        for text in (card_boot.replace('profile = "super"', 'profile = "standard"'),
                     card_boot.replace(SECTION, ''),                                   # no services
                     card_boot.split('\n[boot_state]\n')[0] + '\n[card_data]\n' + card_boot.split('\n[card_data]\n')[1],
                     card_boot + '\n[bios]\n' + bios,                                 # BIOS as well
                     self.declared + assets.split('\n[card_data]\n')[0]):             # boot_state on a reset boot
            with self.subTest(text=text[-120:]):
                self.descriptor.write_text(text)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_a_card_data_boot_keeps_the_save_identity_of_its_bios_build(self):
        disc = self.root/'authored.iso'
        disc.write_bytes(bytes(range(256))*64)
        def entry(table, path, digest):
            return f'\n[{table}]\npath = "{path}"\nsha256 = "{digest}"\n'

        disc_entry = entry('disc', 'authored.iso', project.sha256(disc))
        self.descriptor.write_text(self.declared + disc_entry)
        bios_build = project.save_identity(self.verify(), 'c'*64)
        data = self.root/'card-data.bin'
        data.write_bytes(bytes(card_data.CARD_DATA_SIZE))
        prefix = self.plain.split('\n[bios]\n', 1)[0].replace('mode = "system-card-reset"', 'mode = "card-data-boot"')
        card_boot = (prefix + entry('boot_state', 'boot.pceboot', '{boot}')
                     + entry('card_data', 'card-data.bin', project.sha256(data)) + disc_entry + SECTION)
        bios_sha = project.sha256(self.root/'authored.pce')

        def identity(name, *digests):
            state = self.root/name
            state.write_bytes(authored_boot_state(*digests))
            self.descriptor.write_text(card_boot.replace('boot.pceboot', name).replace('{boot}', project.sha256(state)))
            return project.save_identity(self.verify(), 'c'*64)

        self.assertEqual(identity('same.pceboot', bios_sha, project.sha256(data), project.sha256(disc)), bios_build)
        self.assertNotEqual(identity('other.pceboot', 'b'*64, project.sha256(data), project.sha256(disc)), bios_build)
        for name, digests in (('data.pceboot', (bios_sha, 'd'*64, project.sha256(disc))),     # other card data
                              ('disc.pceboot', (bios_sha, project.sha256(data), 'e'*64)),     # other disc
                              ('nodisc.pceboot', (bios_sha, project.sha256(data)))):          # captured discless
            with self.subTest(name=name), self.assertRaises(ValueError):
                identity(name, *digests)
        damaged = bytearray(authored_boot_state(bios_sha, project.sha256(data), project.sha256(disc)))
        damaged[20] ^= 1
        (self.root/'damaged.pceboot').write_bytes(damaged)
        self.descriptor.write_text(card_boot.replace('boot.pceboot', 'damaged.pceboot')
                                   .replace('{boot}', project.sha256(self.root/'damaged.pceboot')))
        with self.assertRaises(ValueError):
            project.save_identity(self.verify(), 'c'*64)

    def test_services_exclude_observers_that_assume_unreplaced_execution(self):
        declared = self.verify()
        for options in (dict(disc_origin=True), dict(bus_trace=self.root/'trace.jsonl')):
            with self.subTest(options=options), self.assertRaises(ValueError):
                project.command_for(declared, Path('runner'), **options)


if __name__ == '__main__':
    unittest.main()
