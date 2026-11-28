"""Public opt-in, legacy frontier and closed report replay on authored bytes."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp.cli import main
from pcerecomp import discovery


class StartupClearCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        # Known incoming registers, unknown DP data copied over the stack;
        # continuation must discard registers instead of preserving constants.
        self.code = bytes.fromhex('A9 12 A2 34 A0 56 73 00 20 00 21 00 01 80 FE')
        self.image = self.root / 'authored.pce'
        self.image.write_bytes(self.code + bytes([0xEA]) * (8192-len(self.code)))
        self.seeds = self.root / 'roots.json'
        self.seeds.write_text(json.dumps(dict(format='pce-declared-roots-1', schema=1,
            kind='declared', execution_evidence=False,
            image=dict(sha256=hashlib.sha256(self.image.read_bytes()).hexdigest(),
                       profile='base', header='none', encoding='linear'),
            roots=[dict(pc=0xE000, mpr=[0,248,0,0,0,0,0,0], selector=0, rom_offsets=[0,1])])), encoding='utf-8')

    def invoke(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main(list(map(str, args)))

    def arguments(self, out):
        return ['discover-roots', self.seeds, '--image', self.image, '--out', out,
                '--rom-range', '0:15', '--alu-facts', '--branch-facts', '--stack-facts',
                '--call-depth', '4', '--wram-facts', '--wram-data-range', '0:256',
                '--memory-flow', '--block-transfer-limit', '256']

    def test_opt_in_replays_unknown_restores_and_preserves_legacy_frontier(self):
        old=self.root/'old'; new=self.root/'new'
        originals={p:p.read_bytes() for p in (self.seeds,self.image)}
        self.assertEqual(self.invoke(*self.arguments(old)),0)
        old_graph=discovery.load_discovery(old,self.image)
        self.assertEqual({r['reason'] for r in old_graph.report['unresolved']},{'stack_write_barrier'})
        old_bytes={p.name:p.read_bytes() for p in old.iterdir()}
        self.assertEqual(self.invoke(*self.arguments(new),'--startup-stack-clears'),0)
        new_graph=discovery.load_discovery(new,self.image)
        self.assertEqual(new_graph.report['analysis_policy'],discovery.STARTUP_POLICY)
        self.assertIs(new_graph.report['options']['startup_stack_clears'],True)
        node=next(n for n in new_graph.report['nodes'] if n['pc']==0xE00D)
        self.assertEqual(node['register_facts'],dict(a=None,x=None,y=None))
        self.assertEqual(self.invoke('verify-discovery',new,'--image',self.image),0)
        self.assertEqual({p.name:p.read_bytes() for p in old.iterdir()},old_bytes)
        self.assertEqual({p:p.read_bytes() for p in originals},originals)

    def test_missing_prerequisites_refuse_before_creating_output(self):
        out=self.root/'refused'
        self.assertEqual(self.invoke('discover-roots',self.seeds,'--image',self.image,
                                    '--rom-range','0:15','--startup-stack-clears','--out',out),2)
        self.assertFalse(out.exists())


if __name__=='__main__':unittest.main()
