"""Public entry points retain private inputs and refuse stale source associations."""
import contextlib
import io
import json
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

    def test_composition_keeps_original_layers_and_deduplicates_exact_layers(self):
        from pcerecomp.coverage_atlas import export_atlas, write_atlas
        left = export_atlas(self.image)
        right = export_atlas(self.image)
        right['extensions']['note'] = 'Independent advisory layer'
        a=self.root/'a.json'; b=self.root/'b.json'; combined=self.root/'combined.json'
        write_atlas(left,a);write_atlas(right,b)
        self.assertEqual(self.run_cli('coverage-compose',a,b,'--image',self.image,'--out',combined),0)
        value=load_atlas(combined,self.image)
        self.assertEqual(len(value['extensions']['composition']['layers']),2)
        refused=self.root/'duplicate.json'
        self.assertEqual(self.run_cli('coverage-compose',a,a,'--image',self.image,'--out',refused),0)
        self.assertEqual(len(load_atlas(refused,self.image)['extensions']['composition']['layers']),1)

    def test_static_export_uses_declared_mapping_without_execution_hits(self):
        import hashlib
        image=self.root/'authored.pce';image.write_bytes(bytes.fromhex('A9 42')+bytes(8190))
        roots=self.root/'roots.json'
        roots.write_text(json.dumps(dict(format='pce-declared-roots-1',schema=1,kind='declared',execution_evidence=False,
            image=dict(sha256=hashlib.sha256(image.read_bytes()).hexdigest(),profile='base',header='none',encoding='linear'),
            roots=[dict(pc=0xE000,mpr=[0]*8,selector=0,rom_offsets=[0,1])])),encoding='utf-8')
        out=self.root/'static.json'
        self.assertEqual(self.run_cli('coverage-export',image,'--declarations',roots,'--out',out),0)
        value=load_atlas(out,image)
        self.assertEqual(value['identities'],[])
        self.assertEqual(value['extensions']['static']['identities'][0]['source_offsets'],[0,1])
        self.assertEqual(value['ranges'][0]['counts'],{})
        self.assertEqual(self.run_cli('coverage-export',image,'--declarations',roots,'--physical-base','0','--out',self.root/'bad.json'),2)
        from pcerecomp.discovery import discover_roots, load_discovery
        graph=self.root/'graph'
        discover_roots(roots,image,graph,rom_ranges=[(0,2)],instruction_limit=4)
        before={p.name:p.read_bytes() for p in graph.iterdir()}
        self.assertEqual(self.run_cli('coverage-export',image,'--discovery',graph,'--out',graph/'atlas.json'),2)
        self.assertEqual({p.name:p.read_bytes() for p in graph.iterdir()},before)
        load_discovery(graph,image).revalidate()


if __name__=='__main__':unittest.main()
