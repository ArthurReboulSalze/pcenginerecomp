"""Fail fast, with one clear message, when a reviewed SDK source changes unregistered.

Native catalogue admission accepts only emitter/ISA sources whose SHA256 has a
reviewed selection contract. An edit to emitter.py without registering its new
hash otherwise surfaces as dozens of unrelated-looking catalogue failures.
"""
import hashlib
from pathlib import Path
import unittest

from pcerecomp import native_catalog

ROOT = Path(native_catalog.__file__).resolve().parent


def digest(name):
    return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()


class ReviewedSourceTests(unittest.TestCase):
    def test_current_emitter_has_a_reviewed_selection_contract(self):
        actual = digest('emitter.py')
        self.assertIn(actual, native_catalog._EMITTER_SOURCES,
            f'pcerecomp/emitter.py SHA256 {actual} is not registered in native_catalog._EMITTER_SOURCES. '
            'Review whether the change alters opcode/identity selection, then register it with its '
            'contracts (_DECLARED/_SOURCE_SET/_OVERLAY/_CD_LOADS_EMITTER_SOURCES as applicable).')
        for name in ('_DECLARED_EMITTER_SOURCES', '_SOURCE_SET_EMITTER_SOURCES',
                     '_OVERLAY_EMITTER_SOURCES', '_CD_LOADS_EMITTER_SOURCES'):
            with self.subTest(contract=name):
                self.assertIn(actual, getattr(native_catalog, name),
                    f'pcerecomp/emitter.py SHA256 {actual} is missing from native_catalog.{name}')

    def test_current_isa_matches_its_reviewed_pin(self):
        actual = digest('isa.py')
        self.assertEqual(actual, native_catalog._ISA_SHA,
            f'pcerecomp/isa.py SHA256 {actual} differs from native_catalog._ISA_SHA; '
            'review the instruction-set change and update the pin deliberately.')


if __name__ == '__main__':
    unittest.main()
