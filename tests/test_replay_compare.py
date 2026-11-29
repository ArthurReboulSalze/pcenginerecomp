"""Authored external frame evidence: complete streams, phases and raw closure."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pcerecomp import replay_compare as rc


class ReplayCompareTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.manifest=dict(kind='manifest',format=rc.FORMAT,schema=1,
            identity=dict(source_sha256='1'*64,movie_sha256='2'*64,recording_sha256='3'*64),
            profile=dict(id='authored-reference',description='Authored callback model',core_sha256='4'*64,settings_sha256='5'*64),
            phase=dict(id='authored-after-frame-v1',description='Same authored instruction and device boundary',qualification_sha256='6'*64),
            domains=[dict(name='wram',bytes=4,description='Four authored RAM bytes',origin='Synthetic reference domain')],
            first_frame=0,frame_count=3)
    def evidence(self,name,values=None,**changes):
        manifest=copy.deepcopy(self.manifest);manifest.update(changes)
        if values is None:values=[bytes([n,0,0,0]) for n in range(manifest['frame_count'])]
        rows=(dict(frame=manifest['first_frame']+n,blocks={'wram':raw}) for n,raw in enumerate(values))
        return rc.write_evidence(self.root/name,manifest,rows)
    @staticmethod
    def rewrite(path,change):
        rows=[json.loads(line) for line in path.read_bytes().splitlines()]
        change(rows)
        if rows and rows[-1].get('kind')=='complete':
            rows[-1]['records_sha256']=hashlib.sha256(b''.join(rc._encoded(r) for r in rows[:-1])).hexdigest()
        path.write_bytes(b''.join(rc._encoded(r) for r in rows))
    def test_complete_equal_streams_allow_distinct_pinned_producers(self):
        a=self.evidence('a');profile=dict(self.manifest['profile'],id='authored-toolkit',core_sha256='7'*64)
        b=self.evidence('b',profile=profile)
        result=rc.compare(a,b)
        self.assertTrue(result['passed']);self.assertEqual(result['frames'],3)
        self.assertIsNone(result['first_difference']);self.assertEqual(result['differing_bytes'],0)
        self.assertNotEqual(result['profiles']['a'],result['profiles']['b'])
    def test_first_exact_byte_preceding_ring_and_sustained_ranges(self):
        self.manifest['frame_count']=7;self.manifest['first_frame']=10
        a=self.evidence('a',[b'0000']*7)
        b=self.evidence('b',[b'0000',b'0100',b'0220',b'0330',b'0000',b'0000',b'9000'])
        result=rc.compare(a,b,history=2,sustained_frames=2,sustained_bytes=1)
        self.assertFalse(result['passed'])
        self.assertEqual(result['first_difference'],dict(frame=11,block='wram',offset=1,a=48,b=49))
        self.assertEqual([r['frame'] for r in result['preceding_frames']],[10])
        self.assertEqual(result['sustained_ranges'],[dict(first_frame=11,last_frame=13,frames=3)])
        self.assertEqual(result['differing_frames'],4);self.assertEqual(result['differing_bytes'],6)
    def test_different_byte_after_stream_chunk_boundary(self):
        size=rc.CHUNK_BYTES+7;self.manifest['domains'][0]['bytes']=size
        left=bytes(size);right=bytearray(left);right[-2]=255
        a=self.evidence('a',[left]*3);b=self.evidence('b',[bytes(right)]*3)
        result=rc.compare(a,b,sustained_frames=3)
        self.assertEqual(result['first_difference']['offset'],size-2)
        self.assertEqual(result['differing_bytes'],3)
        self.assertEqual(result['sustained_ranges'][0]['frames'],3)
    def test_later_corrupt_member_refuses_even_after_early_real_mismatch(self):
        a=self.evidence('a',[b'0000']*3);b=self.evidence('b',[b'1000']*3)
        late=b.parent/'raw/payload.bin'
        with late.open('r+b') as stream:stream.seek(8);stream.write(b'9999')
        with self.assertRaisesRegex(rc.EvidenceError,'SHA256'):rc.compare(a,b)
    def test_truncated_or_missing_footer_never_passes_common_prefix(self):
        for name,mode in [('missing','missing'),('partial','partial'),('frame','frame')]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');raw=b.read_bytes()
            lines=raw.splitlines(keepends=True)
            b.write_bytes(b''.join(lines[:-1]) if mode=='missing' else raw[:-4] if mode=='partial' else b''.join(lines[:-2]))
            with self.subTest(mode=mode),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_extra_trailing_frame_or_bytes_rejected(self):
        for name,extra in [('frame',rc._encoded(dict(kind='frame',frame=3,blocks=[]))),('space',b' ')]:
            a=self.evidence(name+'a');b=self.evidence(name+'b')
            with b.open('ab') as stream:stream.write(extra)
            with self.subTest(name=name),self.assertRaisesRegex(rc.EvidenceError,'Trailing'):rc.compare(a,b)
    def test_reordered_nonmonotonic_duplicate_and_missing_frames_rejected(self):
        for name,edit in [('duplicate',lambda rows:rows[2].update(frame=0)),('missing',lambda rows:rows.pop(2)),
                          ('reorder',lambda rows:rows.__setitem__(slice(1,3),[rows[2],rows[1]]))]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');self.rewrite(b,edit)
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_missing_duplicate_extra_block_and_domain_size_refuse(self):
        for name,edit in [('missing',lambda rows:rows[1].update(blocks=[])),
                ('duplicate',lambda rows:rows[1]['blocks'].append(dict(rows[1]['blocks'][0]))),
                ('name',lambda rows:rows[1]['blocks'][0].update(name='unknown')),
                ('size',lambda rows:rows[1]['blocks'][0].update(bytes=3))]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');self.rewrite(b,edit)
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_source_movie_recording_phase_and_domain_contract_mismatch_refuse(self):
        edits=[('source',lambda m:m['identity'].update(source_sha256='9'*64)),
               ('movie',lambda m:m['identity'].update(movie_sha256='9'*64)),
               ('recording',lambda m:m['identity'].update(recording_sha256='9'*64)),
               ('phase',lambda m:m['phase'].update(id='other-boundary')),
               ('domain',lambda m:m['domains'][0].update(description='Different mapping')),
               ('span',lambda m:m.update(first_frame=1))]
        for name,edit in edits:
            a=self.evidence(name+'a');m=copy.deepcopy(self.manifest);edit(m)
            b=rc.write_evidence(self.root/(name+'b'),m,[dict(frame=m['first_frame']+n,blocks={'wram':bytes([n,0,0,0])}) for n in range(3)])
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_strict_json_duplicate_nonfinite_noncanonical_and_unknown_fields(self):
        for name,edit in [('duplicate',lambda raw:raw.replace(b'"schema":1',b'"schema":1,"schema":1',1)),
                ('nan',lambda raw:raw.replace(b'"schema":1',b'"schema":NaN',1)),
                ('space',lambda raw:b' '+raw),('unknown',lambda raw:raw.replace(b'"schema":1',b'"schema":1,"unknown":0',1))]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');b.write_bytes(edit(b.read_bytes()))
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_boolean_counts_hash_case_and_footer_hash_mismatch_refuse(self):
        for name,edit in [('frame',lambda rows:rows[1].update(frame=False)),('bytes',lambda rows:rows[1]['blocks'][0].update(bytes=True)),
                ('sha',lambda rows:rows[1]['blocks'][0].update(sha256='A'*64)),('footer',lambda rows:rows[-1].update(frames=True))]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');self.rewrite(b,edit)
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
        a=self.evidence('hasha');b=self.evidence('hashb');rows=b.read_bytes().splitlines();footer=json.loads(rows[-1]);footer['records_sha256']='f'*64
        b.write_bytes(b'\n'.join(rows[:-1])+b'\n'+rc._encoded(footer))
        with self.assertRaisesRegex(rc.EvidenceError,'records SHA256'):rc.compare(a,b)
    def test_member_paths_missing_and_hardlinks_refuse(self):
        for name,bad in [('escape','../outside.bin'),('absolute','C:/outside.bin'),('backslash','raw\\other.bin'),('dot','raw/../a.bin')]:
            a=self.evidence(name+'a');b=self.evidence(name+'b');self.rewrite(b,lambda rows:rows[1]['blocks'][0].update(file=bad))
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
        a=self.evidence('linka');b=self.evidence('linkb');raw=b.parent/'raw/payload.bin';os.link(raw,b.parent/'alias.bin')
        with self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_oversized_line_and_initial_file_bound_refuse(self):
        a=self.evidence('a');b=self.evidence('b')
        with patch.object(rc,'MAX_EVIDENCE_BYTES',10),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
        b.write_bytes(b'x'*(rc.MAX_LINE_BYTES+1)+b'\n')
        with self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_writer_is_exclusive_and_partial_producer_keeps_no_complete_footer(self):
        a=self.evidence('a')
        with self.assertRaises(rc.EvidenceError):self.evidence('a')
        with self.assertRaisesRegex(rc.EvidenceError,'ended before'):
            rc.write_evidence(self.root/'partial',self.manifest,[dict(frame=0,blocks={'wram':b'0000'})])
        partial=self.root/'partial/frames.jsonl'
        self.assertNotIn(b'"kind":"complete"',partial.read_bytes())
        with self.assertRaises(rc.EvidenceError):rc.compare(a,partial)
    def test_empty_declared_span_and_bad_limits_cannot_pass(self):
        m=copy.deepcopy(self.manifest);m['frame_count']=0
        with self.assertRaises(rc.EvidenceError):rc.write_evidence(self.root/'empty',m,[])
        a=self.evidence('a');b=self.evidence('b')
        for limits in (dict(history=True),dict(history=257),dict(sustained_frames=0),dict(sustained_bytes=0)):
            with self.assertRaises(rc.EvidenceError):rc.compare(a,b,**limits)
    def test_cli_success_mismatch_invalid_and_exclusive_report(self):
        a=self.evidence('a');b=self.evidence('b');out=self.root/'report.json'
        self.assertEqual(rc.main([str(a),str(b),'--output',str(out)]),0)
        self.assertTrue(json.loads(out.read_bytes())['passed'])
        with self.assertRaises(FileExistsError):rc.main([str(a),str(b),'--output',str(out)])
        c=self.evidence('c',[b'9999']*3)
        with patch('builtins.print'):self.assertEqual(rc.main([str(a),str(c)]),1)
        c.write_bytes(b'truncated')
        with patch('builtins.print'):self.assertEqual(rc.main([str(a),str(c)]),2)

    def test_sequential_payload_has_offsets_and_terminal_whole_member_closure(self):
        a=self.evidence('a');rows=[json.loads(line) for line in a.read_bytes().splitlines()]
        self.assertEqual([r['blocks'][0]['offset'] for r in rows[1:-1]],[0,4,8])
        self.assertEqual(len(list((a.parent/'raw').iterdir())),1)
        payload=a.parent/'raw/payload.bin';member=rows[-1]['members'][0]
        self.assertEqual(member['bytes'],12);self.assertEqual(member['sha256'],hashlib.sha256(payload.read_bytes()).hexdigest())
    def test_earlier_payload_range_changed_during_later_frame_fails_terminal_closure(self):
        a=self.evidence('a');b=self.evidence('b');target=a.parent/'raw/payload.bin'
        original=rc._compare_block;calls=0
        def changed(*args):
            nonlocal calls
            result=original(*args);calls+=1
            if calls==2:
                stamp=target.stat()
                with target.open('r+b') as stream:stream.write(b'xxxx')
                os.utime(target,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            return result
        with patch.object(rc,'_compare_block',changed),self.assertRaisesRegex(rc.EvidenceError,'Terminal raw-member SHA256'):
            rc.compare(a,b)
    def test_offset_extent_and_terminal_membership_fields_are_strict(self):
        edits=[('negative',lambda r:r[1]['blocks'][0].update(offset=-1)),
               ('boolean',lambda r:r[1]['blocks'][0].update(offset=False)),
               ('extent',lambda r:r[1]['blocks'][0].update(offset=999)),
               ('member-duplicate',lambda r:r[-1]['members'].append(dict(r[-1]['members'][0]))),
               ('member-absent',lambda r:r[-1].update(members=[])),
               ('member-sha',lambda r:r[-1]['members'][0].update(sha256='0'*64))]
        for name,edit in edits:
            a=self.evidence(name+'a');b=self.evidence(name+'b');self.rewrite(b,edit)
            with self.subTest(name=name),self.assertRaises(rc.EvidenceError):rc.compare(a,b)
    def test_unused_payload_tail_is_bound_by_terminal_closure(self):
        a=self.evidence('a');b=self.evidence('b');payload=b.parent/'raw/payload.bin'
        with payload.open('ab') as stream:stream.write(b'unobserved')
        with self.assertRaisesRegex(rc.EvidenceError,'extent differs'):rc.compare(a,b)

    def test_member_gaining_hardlink_after_first_read_refuses_operation_closure(self):
        a=self.evidence('a');b=self.evidence('b');target=a.parent/'raw/payload.bin'
        original=rc._compare_block;calls=0
        def linked(*args):
            nonlocal calls
            result=original(*args);calls+=1
            if calls==2:os.link(target,a.parent/'late-alias.bin')
            return result
        with patch.object(rc,'_compare_block',linked),self.assertRaisesRegex(rc.EvidenceError,'changed before operation closure'):
            rc.compare(a,b)

if __name__=='__main__':unittest.main()
