"""Authored execution evidence proves returns and thunk banks; nothing else is trusted."""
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
from tests.test_cd_load_thunks import contract, image as thunk_image

# $4000 JSR $4020 ; $4003 LDA #$11 ; BRA *   callee $4020: PLA PLA PHP PHP RTS
# The callee replaces its return word with unknown status bytes, so the
# analyzer can never prove where it returns.
PLAIN = bytes.fromhex('202040') + bytes.fromhex('a91180fe')
CALLEE = bytes.fromhex('6868080860')
BANK = lambda bank: [bank if i == 3 else b for i, b in enumerate(MPR)]


def plain_image():
    raw = bytearray(0x2000)
    raw[0:len(PLAIN)] = PLAIN
    raw[0x20:0x20+len(CALLEE)] = CALLEE
    return bytes(raw)


class CdLoadEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def media(self, name, raw):
        disc = self.root/f'{name}.iso'
        disc.write_bytes(bytes(2048) + raw + bytes((-len(raw)) % 2048))
        toc = self.root/f'{name}.toc'
        toc.write_text(Toc.from_image(disc).text(), encoding='ascii', newline='\n')
        images = dict(disc=disc, toc=toc)
        path = self.root/f'{name}-map.json'
        path.write_text(json.dumps(dict(format=cd.MAP_FORMAT, schema=1, coordinate=cd.COORDINATE, policy=cd.POLICY,
            media=dict(format='iso', image_sha256=Toc.from_image(disc).image_sha256, toc_sha256=digest(toc.read_bytes())),
            groups=[dict(id='area', mpr=MPR.copy(), loads=[load('body', 1, raw)], roots=[0x4000])])), encoding='utf-8')
        return path, images

    def history(self, name, rows):
        path = self.root/f'{name}-capture.json'
        path.write_text(json.dumps(capture([observation(pc, raw, mpr) for pc, raw, mpr in rows])), encoding='utf-8')
        return compose_history([path], self.root/f'{name}-history').index_path

    def declare(self, name, map_path, images, **options):
        return cd.declare(map_path, self.root/name, **images, analysis_policy=cd.FAR_CALL_POLICY, **options)

    @staticmethod
    def found(admitted):
        return {(row['pc'], tuple(row['mpr'])) for row in admitted.instructions}

    @staticmethod
    def graph(admitted):
        return json.loads(admitted.path.read_bytes())['groups'][0]['analysis']

    def test_executed_continuation_proves_a_return_the_analyzer_cannot(self):
        map_path, images = self.media('plain', plain_image())
        without = self.declare('without', map_path, images)
        self.assertNotIn((0x4003, tuple(MPR)), self.found(without))
        self.assertIn('unknown_return_word', [row['reason'] for row in self.graph(without)['unresolved']])
        evidence = self.history('proved', [(0x4000, (0x20, 0x20, 0x40), MPR), (0x4003, (0xa9, 0x11), MPR)])
        proved = self.declare('proved', map_path, images, evidence_history=evidence)
        self.assertIn((0x4003, tuple(MPR)), self.found(proved))
        self.assertIn((0x4005, tuple(MPR)), self.found(proved))
        graph = self.graph(proved)
        self.assertEqual(graph['summary']['evidenced_returns'], 1)
        edge = next(e for e in graph['edges'] if e['kind'] == 'evidenced_return')
        self.assertEqual((edge['target']['pc'], edge['target']['registers'], edge['evidence']['callee']), (0x4003, [None, None, None], 0x4020))
        stored = json.loads(proved.path.read_bytes())['analysis']['evidence']
        self.assertEqual(len(stored['identities']), 2)
        self.assertEqual(cd.load(proved.path, images, evidence_history=evidence).sha256, proved.sha256)

    def test_call_without_an_executed_continuation_proves_nothing(self):
        map_path, images = self.media('plain', plain_image())
        for name, rows in (('call-only', [(0x4000, (0x20, 0x20, 0x40), MPR)]),
                           ('other-mapping', [(0x4000, (0x20, 0x20, 0x40), BANK(0x90)), (0x4003, (0xa9, 0x11), BANK(0x90))]),
                           ('continuation-only', [(0x4003, (0xa9, 0x11), MPR)])):
            with self.subTest(case=name):
                admitted = self.declare(name, map_path, images, evidence_history=self.history(name, rows))
                self.assertNotIn((0x4003, tuple(MPR)), self.found(admitted))
                self.assertEqual(self.graph(admitted)['summary']['evidenced_returns'], 0)

    def test_thunk_banks_and_continuation_need_execution_evidence(self):
        map_path, images = self.media('thunk', thunk_image())
        rows = [(0x4000, (0x20, 0x10, 0x40), MPR), (0x4003, (0x80, 0x02), MPR), (0x6000, (0xa9, 0x22), BANK(0x81))]
        admitted = self.declare('banks', map_path, images, thunks=[contract()], evidence_history=self.history('banks', rows))
        callee_banks = {mpr[3] for pc, mpr in self.found(admitted) if pc == 0x6000}
        self.assertEqual(callee_banks, {0x81})
        self.assertIn((0x4003, tuple(MPR)), self.found(admitted))
        frontiers = self.graph(admitted)['unresolved']
        self.assertEqual([row['thunk']['bank'] for row in frontiers if row['reason'] == 'thunk_bank_unevidenced'], [0x82])
        # Wrong bytes at the evidenced callee PC/MPR are not evidence for this source.
        wrong = [(0x4000, (0x20, 0x10, 0x40), MPR), (0x4003, (0x80, 0x02), MPR), (0x6000, (0xa9, 0x99), BANK(0x81))]
        stale = self.declare('stale', map_path, images, thunks=[contract()], evidence_history=self.history('stale', wrong))
        self.assertNotIn(0x6000, {pc for pc, _ in self.found(stale)})
        # No executed continuation: the caller does not resume past the thunk.
        unproven = self.declare('unproven', map_path, images, thunks=[contract()],
                                evidence_history=self.history('unproven', rows[:1] + rows[2:]))
        self.assertNotIn((0x4003, tuple(MPR)), self.found(unproven))
        self.assertIn('thunk_return_unevidenced', [row['reason'] for row in self.graph(unproven)['unresolved']])

    def test_stored_evidence_is_canonical_bound_and_rechecked(self):
        map_path, images = self.media('plain', plain_image())
        evidence = self.history('bound', [(0x4000, (0x20, 0x20, 0x40), MPR), (0x4003, (0xa9, 0x11), MPR)])
        admitted = self.declare('bound', map_path, images, evidence_history=evidence)
        original = admitted.path.read_bytes(); document = json.loads(original)
        edits = [lambda d: d['analysis']['evidence']['identities'].pop(),
                 lambda d: d['analysis']['evidence'].update(history_sha256='0'*64) or d['groups'][0]['analysis'].update(nodes=[]),
                 lambda d: d['analysis']['evidence']['identities'].reverse(),
                 lambda d: d['analysis']['evidence'].update(extra=1)]
        for index, edit in enumerate(edits):
            with self.subTest(edit=index):
                changed = copy.deepcopy(document); edit(changed)
                admitted.path.write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaises(ValueError):
                    cd.load(admitted.path, images)
        admitted.path.write_bytes(original)
        other = self.history('other', [(0x4000, (0x20, 0x20, 0x40), MPR)])
        with self.assertRaises(ValueError):
            cd.load(admitted.path, images, evidence_history=other)
        plain = self.declare('plain', map_path, images)
        with self.assertRaises(ValueError):
            cd.load(plain.path, images, evidence_history=evidence)
        self.assertNotIn('evidenced_returns', self.graph(plain)['summary'])
        with self.assertRaises(ValueError):
            cd.declare(map_path, self.root/'candidates', **images, analysis_policy=cd.ANALYSIS_POLICY, evidence_history=evidence)


if __name__ == '__main__':
    unittest.main()
