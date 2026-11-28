"""Public entry points retain private inputs and refuse stale source associations."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from pcerecomp.cli import main
from pcerecomp.coverage_atlas import load_atlas


class CoverageCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.image=self.root/'authored.bin';self.image.write_bytes(b'A'*128+b'\0'*64)

    def run_cli(self,*args):
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            return main([str(a) for a in args])

    def test_json_png_roundtrip_and_source_mismatch(self):
        atlas=self.root/'atlas.json';png=self.root/'atlas.png';imported=self.root/'imported.json'
        self.assertEqual(self.run_cli('coverage-export',self.image,'--out',atlas),0)
        self.assertEqual(self.run_cli('coverage-export',self.image,'--format','png','--out',png),0)
        self.assertEqual(self.run_cli('coverage-import',png,'--image',self.image,'--out',imported),0)
        # Producer and source are the same; PNG envelope is a lossless transport.
        self.assertEqual(load_atlas(atlas),load_atlas(imported))
        self.image.write_bytes(b'B'*192)
        refused=self.root/'refused.json'
        self.assertEqual(self.run_cli('coverage-import',atlas,'--image',self.image,'--out',refused),2)
        self.assertFalse(refused.exists())

    def test_view_advice_compatibility_and_no_overwrite(self):
        atlas=self.root/'atlas.json';html=self.root/'viewer.html';advice=self.root/'advice.json'
        self.assertEqual(self.run_cli('coverage-export',self.image,'--out',atlas),0)
        before=atlas.read_bytes()
        self.assertEqual(self.run_cli('coverage-export',self.image,'--out',atlas),2)
        self.assertEqual(atlas.read_bytes(),before)
        self.assertEqual(self.run_cli('coverage-view',atlas,'--image',self.image,'--out',html),0)
        self.assertIn(b'Coverage atlas',html.read_bytes())
        self.assertEqual(self.run_cli('coverage-analyze',atlas,'--image',self.image,'--padding','--out',advice),0)
        self.assertIn(b'padding_suggestions',advice.read_bytes())
        self.assertEqual(self.run_cli('coverage-export',self.image,'--deepeel-compat','--out',self.root/'invalid.json'),2)
        self.assertFalse((self.root/'invalid.json').exists())


if __name__=='__main__':unittest.main()
