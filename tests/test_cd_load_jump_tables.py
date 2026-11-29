"""Authored consumer-declared JMP (abs,X) dispatch tables, optionally evidence-checked."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp import cd_loads as cd
from pcerecomp.history import compose_history
from pcerecomp.toc import Toc
from tests.test_capture import capture, observation
from tests.test_cd_loads import MPR, load, digest

# $4000 LDX #2 ; JMP ($4010,X)   table $4010: .dw $4020,$4030,$4040
# each target: LDA #imm ; BRA *
DISPATCH = [0x7C, 0x10, 0x40]
TARGETS = {0x4020: 0x21, 0x4030: 0x31, 0x4040: 0x41}


def image():
    raw = bytearray(0x2000)
    raw[0:5] = bytes([0xA2, 0x02] + DISPATCH)
    for index, target in enumerate(TARGETS):
        raw[0x10+2*index:0x12+2*index] = target.to_bytes(2, 'little')
        raw[target-0x4000:target-0x4000+4] = bytes([0xA9, TARGETS[target], 0x80, 0xFE])
    return bytes(raw)


def table(**changes):
    value = dict(pc=0x4002, data=list(DISPATCH), entries=3)
    value.update(changes)
    return value


class CdLoadJumpTableTests(unittest.TestCase):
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

    def declare(self, name='declared', **options):
        return cd.declare(self.map, self.root/name, **self.images, analysis_policy=cd.FAR_CALL_POLICY, **options)

    @staticmethod
    def pcs(admitted):
        return {row['pc'] for row in admitted.instructions}

    @staticmethod
    def graph(admitted):
        return json.loads(admitted.path.read_bytes())['groups'][0]['analysis']

    def test_declared_table_reaches_every_entry_with_provenance(self):
        without = self.declare('without')
        self.assertFalse(set(TARGETS) & self.pcs(without))
        self.assertIn('indirect_jump', [row['reason'] for row in self.graph(without)['unresolved']])
        admitted = self.declare(jump_tables=[table()])
        self.assertTrue(set(TARGETS) <= self.pcs(admitted))
        immediates = {row['data'][1] for row in admitted.instructions if row['pc'] in TARGETS}
        self.assertEqual(immediates, set(TARGETS.values()))
        graph = self.graph(admitted)
        self.assertEqual(graph['summary']['table_jumps'], 1)
        edges = [e for e in graph['edges'] if e['kind'] == 'table_jump']
        self.assertEqual(sorted(e['table']['target'] for e in edges), sorted(TARGETS))
        first = next(e['table'] for e in edges if e['table']['entry'] == 0)
        self.assertEqual((first['low']['logical'], first['low']['value'], first['low']['provenance']['offset']), (0x4010, 0x20, 0x10))
        self.assertNotIn('table_jumps', self.graph(without)['summary'])
        self.assertEqual(cd.load(admitted.path, self.images).sha256, admitted.sha256)

    def test_mismatched_dispatch_is_an_explicit_frontier(self):
        admitted = self.declare('mismatch', jump_tables=[table(data=[0x7C, 0x12, 0x40])])
        self.assertFalse(set(TARGETS) & self.pcs(admitted))
        self.assertIn('jump_table_mismatch', [row['reason'] for row in self.graph(admitted)['unresolved']])

    def test_evidence_limits_the_table_to_executed_targets(self):
        rows = [observation(0x4020, (0xA9, 0x21), MPR), observation(0x4040, (0xA9, 0x41), MPR)]
        path = self.root/'capture.json'; path.write_text(json.dumps(capture(rows)), encoding='utf-8')
        history = compose_history([path], self.root/'history').index_path
        admitted = self.declare('evidenced', jump_tables=[table()], evidence_history=history)
        self.assertEqual(set(TARGETS) & self.pcs(admitted), {0x4020, 0x4040})
        skipped = [row['table']['target'] for row in self.graph(admitted)['unresolved'] if row['reason'] == 'table_target_unevidenced']
        self.assertEqual(skipped, [0x4030])

    def test_contract_validation_and_tampering(self):
        bad = [dict(table(), extra=1), table(data=[0x6C, 0x10, 0x40]), table(data=[0x7C, 0x10]), table(entries=0),
               table(entries=257), table(pc=0x10000)]
        for index, row in enumerate(bad):
            with self.subTest(case=index), self.assertRaises(ValueError):
                self.declare(f'bad{index}', jump_tables=[row])
        with self.assertRaises(ValueError):
            self.declare('duplicate', jump_tables=[table(), table()])
        with self.assertRaises(ValueError):
            cd.declare(self.map, self.root/'candidates', **self.images, analysis_policy=cd.ANALYSIS_POLICY, jump_tables=[table()])
        admitted = self.declare(jump_tables=[table()])
        original = admitted.path.read_bytes(); document = json.loads(original)
        for index, edit in enumerate([lambda d: d['analysis']['jump_tables'][0].update(entries=2),
                                      lambda d: d['analysis'].pop('jump_tables')]):
            with self.subTest(edit=index):
                changed = copy.deepcopy(document); edit(changed)
                admitted.path.write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaises(ValueError):
                    cd.load(admitted.path, self.images)
        admitted.path.write_bytes(original)
        cd.load(admitted.path, self.images)


if __name__ == '__main__':
    unittest.main()
