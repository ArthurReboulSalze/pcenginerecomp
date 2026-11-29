"""Authored digest-recorded CD analysis graphs admit exactly what full graphs admit."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp import cd_loads as cd
from pcerecomp.toc import Toc
from tests.test_cd_loads import MPR, load, digest

# Authored call/return body with a loop, so states outnumber instructions.
BODY = bytes.fromhex('200840a92280fe00a91160')


class CdLoadGraphDigestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        disc = self.root/'disc.iso'
        disc.write_bytes(bytes(2048) + BODY + bytes((-len(BODY)) % 2048))
        toc = self.root/'toc.txt'
        toc.write_text(Toc.from_image(disc).text(), encoding='ascii', newline='\n')
        self.images = dict(disc=disc, toc=toc)
        document = dict(format=cd.MAP_FORMAT, schema=1, coordinate=cd.COORDINATE, policy=cd.POLICY,
            media=dict(format='iso', image_sha256=Toc.from_image(disc).image_sha256,
                       toc_sha256=digest(toc.read_bytes())),
            groups=[dict(id=f'area{n}', mpr=MPR.copy(), loads=[load('body', 1, BODY)], roots=[0x4000])
                    for n in range(3)])
        self.map = self.root/'map.json'
        self.map.write_text(json.dumps(document), encoding='utf-8')

    def declare(self, name, **options):
        return cd.declare(self.map, self.root/name, **self.images, analysis_policy=cd.ANALYSIS_POLICY, **options)

    def test_digest_admits_the_same_declarations_as_the_full_graph(self):
        full = self.declare('full')
        compact = self.declare('digest', graph_record='digest')
        for field in ('instructions', 'roots', 'diagnostics'):
            with self.subTest(field=field):
                self.assertEqual(getattr(compact, field), getattr(full, field))
        source = compact.source_metadata; source.pop('map_sha256'); expected = full.source_metadata; expected.pop('map_sha256')
        self.assertEqual(source, expected)
        stored = json.loads(compact.path.read_bytes())
        self.assertEqual(stored['graph_record'], cd.GRAPH_DIGEST)
        graphs = [g['analysis'] for g in json.loads(full.path.read_bytes())['groups']]
        for record, graph in zip((g['analysis'] for g in stored['groups']), graphs):
            self.assertEqual(record, cd._graph_digest(graph))
            self.assertNotIn('nodes', record); self.assertNotIn('edges', record)
            self.assertEqual(record['summary'], graph['summary'])
        self.assertLess(compact.path.stat().st_size, full.path.stat().st_size)
        self.assertEqual(cd.load(compact.path, self.images).sha256, compact.sha256)

    def test_digest_tampering_and_contract_changes_refuse(self):
        admitted = self.declare('digest', graph_record='digest')
        original = admitted.path.read_bytes(); document = json.loads(original)
        edits = [lambda d: d['groups'][0]['analysis'].update(sha256='0'*64),
                 lambda d: d['groups'][1]['analysis'].update(size_bytes=1),
                 lambda d: d['groups'][2]['analysis']['summary'].update(states=0),
                 lambda d: d['groups'][0]['analysis'].update(unresolved=[]) if d['groups'][0]['analysis']['unresolved']
                           else d['groups'][0]['analysis'].update(unresolved=[{}]),
                 lambda d: d['groups'][0]['analysis'].update(record='other'),
                 lambda d: d.update(graph_record='other'),
                 lambda d: d.pop('graph_record'),
                 lambda d: d['analysis'].update(policy='guess')]
        for index, edit in enumerate(edits):
            with self.subTest(edit=index):
                changed = copy.deepcopy(document); edit(changed)
                admitted.path.write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaises(ValueError):
                    cd.load(admitted.path, self.images)
        admitted.path.write_bytes(original)
        cd.load(admitted.path, self.images)

    def test_digest_requires_analysis_and_a_known_record(self):
        with self.assertRaises(ValueError):
            cd.declare(self.map, self.root/'legacy', **self.images, graph_record='digest')
        with self.assertRaises(ValueError):
            self.declare('unknown', graph_record='compressed')
        self.assertFalse((self.root/'legacy').exists()); self.assertFalse((self.root/'unknown').exists())
        full = json.loads(self.declare('full').path.read_bytes())
        self.assertNotIn('graph_record', full)
        self.assertIn('nodes', full['groups'][0]['analysis'])

    def test_cli_selects_the_digest_record(self):
        from pcerecomp import cli
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(['declare-cd-loads', str(self.map), '--disc', str(self.images['disc']),
                             '--toc', str(self.images['toc']), '--out', str(self.root/'cli'),
                             '--analysis-policy', cd.ANALYSIS_POLICY, '--graph-record', 'digest'])
        self.assertIn(code, (0, None))
        self.assertEqual(json.loads((self.root/'cli/roots.json').read_bytes())['graph_record'], cd.GRAPH_DIGEST)


if __name__ == '__main__':
    unittest.main()
