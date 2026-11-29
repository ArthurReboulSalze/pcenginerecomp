"""Authored consumer-declared bank-call thunks: exact bodies, inline targets, declared banks."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp import cd_loads as cd
from pcerecomp.toc import Toc
from tests.test_cd_loads import MPR, load, digest

# One load at $100000 (bank $80 at logical $4000, slot 2).
#   $4000 JSR $4010 ; $4003 BRA +2 ; $4005 .dw $6000 ; $4007 LDA #$11 ; BRA *
#   $4010 thunk body (authored bytes; never traversed)
# Callee at logical $6000 (slot 3): bank $81 -> LDA #$22, bank $82 -> LDA #$33.
CALLER = bytes.fromhex('201040') + bytes.fromhex('8002') + bytes.fromhex('0060') + bytes.fromhex('a91180fe')
THUNK = bytes.fromhex('48a50f53086860')


def image():
    raw = bytearray(0x6000)
    raw[0:len(CALLER)] = CALLER
    raw[0x10:0x10+len(THUNK)] = THUNK
    raw[0x2000:0x2004] = bytes.fromhex('a92280fe')
    raw[0x4000:0x4004] = bytes.fromhex('a93380fe')
    return bytes(raw)


def contract(**changes):
    value = dict(entry=0x4010, body=list(THUNK), target_offset=5, continuation=3, slot=3, banks=[0x81, 0x82])
    value.update(changes)
    return value


class CdLoadThunkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        raw = image()
        disc = self.root/'disc.iso'
        disc.write_bytes(bytes(2048) + raw + bytes((-len(raw)) % 2048))
        toc = self.root/'toc.txt'
        toc.write_text(Toc.from_image(disc).text(), encoding='ascii', newline='\n')
        self.images = dict(disc=disc, toc=toc)
        self.map = self.root/'map.json'
        self.map.write_text(json.dumps(dict(format=cd.MAP_FORMAT, schema=1, coordinate=cd.COORDINATE, policy=cd.POLICY,
            media=dict(format='iso', image_sha256=Toc.from_image(disc).image_sha256, toc_sha256=digest(toc.read_bytes())),
            groups=[dict(id='area', mpr=MPR.copy(), loads=[load('body', 1, raw)], roots=[0x4000])])), encoding='utf-8')

    def declare(self, name='declared', thunks=None, policy=cd.FAR_CALL_POLICY):
        return cd.declare(self.map, self.root/name, **self.images, analysis_policy=policy, thunks=thunks)

    @staticmethod
    def identities(admitted):
        return {(row['pc'], tuple(row['mpr'])) for row in admitted.instructions}

    def graph(self, admitted):
        return json.loads(admitted.path.read_bytes())['groups'][0]['analysis']

    def test_declared_thunk_reaches_callee_under_each_bank_and_resumes_caller(self):
        admitted = self.declare(thunks=[contract()])
        found = self.identities(admitted)
        caller = tuple(MPR)
        for pc in (0x4000, 0x4003, 0x4007, 0x4009):
            self.assertIn((pc, caller), found)
        for bank in (0x81, 0x82):
            mapping = tuple(bank if i == 3 else b for i, b in enumerate(MPR))
            self.assertIn((0x6000, mapping), found)
            self.assertIn((0x6002, mapping), found)
        self.assertNotIn((0x4010, caller), found)
        callee = {row['data'][1] for row in admitted.instructions if row['pc'] == 0x6000}
        self.assertEqual(callee, {0x22, 0x33})
        graph = self.graph(admitted)
        self.assertEqual(graph['summary']['thunk_calls'], 1)
        kinds = [edge['kind'] for edge in graph['edges'] if 'thunk' in edge]
        self.assertEqual(sorted(kinds), ['thunk_continuation', 'thunk_target', 'thunk_target'])
        target = next(edge['thunk'] for edge in graph['edges'] if edge['kind'] == 'thunk_target')
        self.assertEqual((target['target'], target['low']['logical'], target['low']['value']), (0x6000, 0x4005, 0x00))
        self.assertEqual(target['low']['provenance']['offset'], 5)
        resumed = next(edge['target'] for edge in graph['edges'] if edge['kind'] == 'thunk_continuation')
        self.assertEqual((resumed['pc'], resumed['mpr'], resumed['registers']), (0x4003, MPR, [None, None, None]))
        self.assertEqual(cd.load(admitted.path, self.images).sha256, admitted.sha256)

    def test_without_a_contract_the_callee_is_not_reached_and_graphs_are_unchanged(self):
        admitted = self.declare()
        self.assertNotIn(0x6000, {pc for pc, _ in self.identities(admitted)})
        graph = self.graph(admitted)
        self.assertNotIn('thunk_calls', graph['summary'])
        self.assertNotIn('thunks', json.loads(admitted.path.read_bytes())['analysis'])

    def test_unmatched_body_or_unauthenticated_callee_stays_an_explicit_frontier(self):
        body = list(THUNK); body[1] ^= 0xFF
        admitted = self.declare('mismatch', thunks=[contract(body=body)])
        found = self.identities(admitted)
        self.assertNotIn(0x6000, {pc for pc, _ in found})
        self.assertNotIn((0x4003, tuple(MPR)), found)
        self.assertIn('thunk_body_unproven', [row['reason'] for row in self.graph(admitted)['unresolved']])
        outside = self.declare('outside', thunks=[contract(banks=[0x81, 0x90])])
        banks = {mpr[3] for pc, mpr in self.identities(outside) if pc == 0x6000}
        self.assertEqual(banks, {0x81})
        self.assertTrue(any(row.get('state', {}).get('mpr', [None]*8)[3] == 0x90
                            for row in self.graph(outside)['unresolved']))

    def test_contract_validation_is_strict_and_canonical(self):
        bad = [dict(contract(), extra=1), contract(slot=1), contract(slot=8), contract(target_offset=2),
               contract(continuation=2), contract(banks=[0x82, 0x81]), contract(banks=[]), contract(body=[]),
               contract(body=[256]), contract(entry=0x10000)]
        for index, row in enumerate(bad):
            with self.subTest(case=index), self.assertRaises(ValueError):
                self.declare(f'bad{index}', thunks=[row])
        with self.assertRaises(ValueError):
            self.declare('duplicate', thunks=[contract(), contract()])
        with self.assertRaises(ValueError):
            self.declare('candidates', thunks=[contract()], policy=cd.ANALYSIS_POLICY)
        with self.assertRaises(ValueError):
            cd.declare(self.map, self.root/'nopolicy', **self.images, thunks=[contract()])

    def test_cli_reads_a_contract_file(self):
        from pcerecomp import cli
        import contextlib, io
        contracts = self.root/'thunks.json'; contracts.write_text(json.dumps([contract()]), encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(['declare-cd-loads', str(self.map), '--disc', str(self.images['disc']),
                             '--toc', str(self.images['toc']), '--out', str(self.root/'cli'),
                             '--analysis-policy', cd.FAR_CALL_POLICY, '--thunks', str(contracts)])
        self.assertIn(code, (0, None))
        stored = json.loads((self.root/'cli/roots.json').read_bytes())
        self.assertEqual(stored['analysis']['thunks'], [contract()])

    def test_tampered_contract_in_a_declaration_refuses(self):
        admitted = self.declare(thunks=[contract()])
        original = admitted.path.read_bytes(); document = json.loads(original)
        edits = [lambda d: d['analysis']['thunks'][0].update(banks=[0x81]),
                 lambda d: d['analysis']['thunks'][0].update(target_offset=6),
                 lambda d: d['analysis']['thunks'][0].update(unknown=True),
                 lambda d: d['analysis'].pop('thunks')]
        for index, edit in enumerate(edits):
            with self.subTest(edit=index):
                changed = copy.deepcopy(document); edit(changed)
                admitted.path.write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaises(ValueError):
                    cd.load(admitted.path, self.images)
        admitted.path.write_bytes(original)
        cd.load(admitted.path, self.images)


if __name__ == '__main__':
    unittest.main()
