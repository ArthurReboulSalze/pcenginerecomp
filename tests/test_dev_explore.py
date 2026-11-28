"""Authored controller tests; callback models do not constitute guest execution."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import dev_explore as ex


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.seed = self.root / 'seed.pcec'
        self.seed.write_bytes(b'authored callback checkpoint model, not an encoded guest state')
        self.artifact = self.root / 'package.model'; self.artifact.write_bytes(b'authored package model')
        self.sources = patch.object(ex, '_sources', return_value={'controller': 'authored'})
        self.identity = patch.object(ex.project, 'source_identity', return_value={'revision': 'authored'})
        self.sources.start(); self.identity.start()
        self.addCleanup(self.sources.stop); self.addCleanup(self.identity.stop)
        self.binding = dict(schema=1, sdk={'revision': 'authored'}, helpers={'controller': 'authored'},
                            package={'identity': 'authored'}, artifacts=[ex._pin(self.artifact)])
        self.calls = []

    def start(self, name='frontier', choices=None, **options):
        directory = self.root / name
        ex.initialize(directory, binding=self.binding, seed_checkpoint=self.seed,
            choices=choices or [dict(port=0, mask=0, frames=2)], **options)
        return directory

    def runner(self, parent, plan, case):
        self.calls.append((parent, copy.deepcopy(plan), case))
        mask = plan['steps'][0]['mask']
        origin = dict(sha256=ex._pin(parent)['sha256'], ticks=100, frame=3,
                      native_steps=10, interpreter_steps=2)
        imported = dict(resumed=True, origin=origin, window=dict(ticks=0, native_steps=0, interpreter_steps=0),
                        audio_origin=dict(pending_pcm_frames=7, source_wav_frames=11))
        before = dict(frame=3, ticks=100, paused=True, host=dict(native_steps=10, interpreter_steps=2,
                      checkpoint=copy.deepcopy(imported)))
        after = copy.deepcopy(before); after['frame'] += plan['max_frames']; after['ticks'] = 160
        after['host']['native_steps'] = 15
        after['host']['checkpoint']['window'] = dict(ticks=60, native_steps=5, interpreter_steps=0)
        child = case / 'child.pcec'; child.write_bytes(b'authored child checkpoint ' + str(mask).encode())
        saved = dict(sha256=ex._pin(child)['sha256'], frame=after['frame'], ticks=160, native_steps=15, interpreter_steps=2)
        route = dict(ok=True, plan=plan, advanced_frames=plan['max_frames'],
                     checkpoints=[dict(verified=True, response=dict(checkpoint=saved))])
        capture = dict(schema=1, runtime_abi=29, capacity=10, dropped_instructions=0,
            unreadable_instructions=0, retired_instructions=5, complete=True, checkpoint_origin=origin,
            observations=[dict(pc=0x4000 + mask, mpr=[0, 248, 0, 0, 0, 0, 0, 0],
                physical=[mask], data=[0xEA], native_hits=5, interpreted_hits=0)])
        capture_path = case / 'capture.json'; capture_path.write_text(json.dumps(capture))
        final = case / 'final.json'; final.write_text(json.dumps(dict(stop='dev_quit', native_steps=15,
                                                     interpreter_steps=2, guard_misses=0)))
        return dict(checkpoint=child, capture=capture_path, final_report=final,
                    before=before, status=after, route_report=route, natural_quit=True)

    def test_exact_source_keys_imported_accounting_and_durable_resume(self):
        directory = self.start(choices=[dict(port=0,mask=0,frames=2),dict(port=0,mask=1,frames=2)], max_depth=1)
        first = ex.explore(directory, self.runner, max_cases=1)
        self.assertEqual(first['status'], 'pending'); self.assertEqual(len(self.calls), 1)
        final = ex.explore(directory, self.runner)
        self.assertEqual(final['status'], 'complete'); self.assertEqual(len(final['coverage']), 2)
        self.assertEqual(final['accepted_frames'], 4); self.assertEqual(final['requested_frames'], 4)
        receipt = ex._json(final['nodes'][0]['attempts'][0]['receipt']['path'])
        self.assertEqual(receipt['result']['fresh_work']['native_steps'], 5)
        self.assertEqual(receipt['result']['imported_origin']['native_steps'], 10)
        self.assertEqual(receipt['result']['imported_audio'],dict(pending_pcm_frames=7,source_wav_frames=11))
        self.assertFalse(receipt['imported_work_is_fresh'])
        ex.explore(directory, self.runner); self.assertEqual(len(self.calls), 2)

    def test_complete_artifact_tampering_rejected_even_same_length_mtime(self):
        directory = self.start(max_depth=1); state = ex.explore(directory, self.runner)
        receipt = ex._json(state['nodes'][0]['attempts'][0]['receipt']['path'])
        capture = Path(receipt['result']['artifacts']['capture']['path']); stat = capture.stat()
        raw = capture.read_bytes(); capture.write_bytes(raw.replace(b'234',b'235'))
        os.utime(capture, ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with self.assertRaises(ex.ExploreError): ex.explore(directory,self.runner)
        self.assertEqual(len(self.calls),1)

    def test_changed_seed_and_package_refuse_before_runner(self):
        for kind in ('seed','package'):
            directory = self.start(name=kind)
            path = self.seed if kind=='seed' else self.artifact
            raw=path.read_bytes();path.write_bytes(b'changed')
            with self.assertRaises(ex.ExploreError):ex.explore(directory,self.runner)
            path.write_bytes(raw)
        self.assertEqual(self.calls,[])

    def test_lost_capture_fault_and_wrong_plan_are_failed_not_expanded(self):
        for kind in ('loss','fault','plan','origin','checkpoint','counts','abi','missing_guard'):
            directory=self.start(name=kind)
            def bad(parent,plan,case):
                result=self.runner(parent,plan,case)
                if kind=='loss':
                    capture=json.loads(result['capture'].read_text());capture.update(complete=False,dropped_instructions=1)
                    result['capture'].write_text(json.dumps(capture))
                elif kind=='fault':result['natural_quit']=False
                elif kind=='plan':result['route_report']['plan']={}
                elif kind=='origin':result['before']['host']['checkpoint']['origin']['sha256']='0'*64
                elif kind=='checkpoint':result['checkpoint'].write_bytes(b'changed')
                elif kind=='abi':
                    capture=json.loads(result['capture'].read_text());capture['runtime_abi']=18
                    result['capture'].write_text(json.dumps(capture))
                elif kind=='missing_guard':
                    final=json.loads(result['final_report'].read_text());del final['guard_misses']
                    result['final_report'].write_text(json.dumps(final))
                else:result['status']['host']['checkpoint']['window']['native_steps']=99
                return result
            state=ex.explore(directory,bad)
            self.assertEqual(state['status'],'failed');self.assertEqual(state['coverage'],[])
            self.assertEqual(len(state['nodes']),1)
            self.assertEqual(state['requested_frames'],2);self.assertEqual(state['accepted_frames'],0)

    def test_exact_checkpoint_dedup_only_and_exhaustive_policy(self):
        directory=self.start(max_depth=3,expand='all')
        state=ex.explore(directory,self.runner)
        # All children have identical raw callback checkpoint bytes: only first expands.
        self.assertEqual(len(self.calls),2);self.assertEqual(len(state['nodes']),2)
        receipt=ex._json(state['nodes'][1]['attempts'][0]['receipt']['path'])
        self.assertTrue(receipt['duplicate_checkpoint']);self.assertEqual(state['status'],'complete')

    def test_caps_explicit_no_silent_identity_or_case_drop(self):
        choices=[dict(port=0,mask=0,frames=2),dict(port=0,mask=1,frames=2)]
        directory=self.start(name='cases',choices=choices,max_cases=1,max_depth=1)
        self.assertEqual(ex.explore(directory,self.runner)['status'],'capped')
        directory=self.start(name='frames',choices=choices,max_frames=2,max_depth=1)
        state=ex.explore(directory,self.runner)
        self.assertEqual(state['status'],'capped');self.assertEqual(state['accepted_frames'],2)
        directory=self.start(name='identities',choices=choices,max_identities=1,max_depth=1)
        state=ex.explore(directory,self.runner)
        self.assertEqual(state['status'],'capped');self.assertEqual(len(state['coverage']),1)
        receipt=ex._json(state['nodes'][1]['attempts'][0]['receipt']['path'])
        self.assertFalse(receipt['execution_qualified']);self.assertIsNotNone(receipt['retained_result'])

    def test_interrupted_claim_requires_retirement_opt_in_and_preserves_failed_evidence(self):
        directory=self.start(max_cases=1,max_depth=1)
        def interrupted(parent,plan,case):raise KeyboardInterrupt('authored controller interruption')
        with self.assertRaises(KeyboardInterrupt):ex.explore(directory,interrupted)
        with self.assertRaisesRegex(ex.ExploreError,'explicit recovery'):ex.explore(directory,self.runner)
        state=ex.explore(directory,self.runner,recover_interrupted=True)
        self.assertEqual(state['status'],'complete');self.assertEqual(state['requested_frames'],4)
        self.assertEqual(len(state['nodes'][0]['attempts']),2)
        old=state['nodes'][0]['attempts'][0]
        self.assertEqual(ex._json(old['interrupted_receipt']['path'])['status'],'failed')
        self.assertNotEqual(old['directory'],state['nodes'][0]['attempts'][1]['directory'])
        ex.explore(directory,self.runner)

    def test_choice_validation_new_destinations_and_binding_types(self):
        for choice in (dict(port=0,mask=True,frames=2),dict(port=5,mask=0,frames=2),
                       dict(port=0,mask=0,frames=0),dict(port=0,mask=4096,frames=2),dict(pc=0x1234)):
            with self.assertRaises(ValueError):self.start(choices=[choice])
            self.assertFalse((self.root/'frontier').exists())
        directory=self.start()
        with self.assertRaises(FileExistsError):self.start()
        with self.assertRaises(ex.ExploreError):ex.explore(directory,self.runner,recover_interrupted=1)

    def test_reference_adapter_uses_supported_reference_frames_only(self):
        class Client:
            timeout=30
            def advance(self,n,**kw):return n,kw
            def call(self,*a,**k):return a,k
        proxy=ex._ReferenceClient(Client())
        self.assertEqual(proxy.advance(12),(12,{'reference':True}))
        proxy.timeout=4;self.assertEqual(proxy.client.timeout,4)

    def test_novelty_uses_full_mapping_and_bytes_not_pc_alone(self):
        choices=[dict(port=0,mask=i,frames=2) for i in range(3)]
        directory=self.start(choices=choices,max_depth=1)
        def changed(parent,plan,case):
            result=self.runner(parent,plan,case);mask=plan['steps'][0]['mask']
            capture=json.loads(result['capture'].read_text());row=capture['observations'][0]
            row['pc']=0x4000;row['mpr'][2]=mask%2;row['physical']=[(mask%2)<<13]
            row['data']=[0x18 if mask==2 else 0xEA]
            result['capture'].write_text(json.dumps(capture));return result
        state=ex.explore(directory,changed)
        self.assertEqual(state['status'],'complete');self.assertEqual(len(state['coverage']),3)
        self.assertEqual({key[0] for key in state['coverage']},{0x4000})

    def test_mutable_frontier_counters_tree_checkpoint_and_caps_fail_closed(self):
        directory=self.start(max_depth=1);ex.explore(directory,self.runner)
        frontier=directory/'frontier.json';original=frontier.read_bytes()
        def field(name,value):return lambda state:state.update({name:value})
        mutations=[field('requested_frames',0),field('accepted_frames',0),field('claimed_cases',0),
            field('checkpoint_hashes',[]),field('coverage',[]),field('caps',['invented cap']),
            field('status','capped'),field('nodes',[]),
            lambda s:s['nodes'][0].update(parent=999),lambda s:s['nodes'][0].update(depth=99),
            lambda s:s['nodes'][0].update(choice=99),lambda s:s['nodes'][0].update(status='capped'),
            lambda s:s['nodes'][0]['checkpoint'].update(sha256='0'*64)]
        for index,mutate in enumerate(mutations):
            value=json.loads(original);mutate(value);frontier.write_text(json.dumps(value))
            with self.subTest(change=index),self.assertRaises((ValueError,KeyError,IndexError)):
                ex.explore(directory,self.runner)
            frontier.write_bytes(original)
        self.assertEqual(len(self.calls),1)

    def test_optional_callback_wire_and_other_evidence_are_hash_bound_on_resume(self):
        directory=self.start(max_depth=1)
        def with_evidence(parent,plan,case):
            result=self.runner(parent,plan,case);wire=case/'wire.model';wire.write_bytes(b'authored wire-model evidence')
            result['evidence']={'wire':wire};return result
        state=ex.explore(directory,with_evidence);receipt=ex._json(state['nodes'][0]['attempts'][0]['receipt']['path'])
        wire=Path(receipt['result']['evidence']['wire']['path']);wire.write_bytes(b'changed')
        with self.assertRaises(ex.ExploreError):ex.explore(directory,with_evidence)
        self.assertEqual(len(self.calls),1)

    def test_claim_before_outputs_recovers_mkdir_plan_and_frontier_write_interruptions(self):
        for edge in ('mkdir','plan','claim_save'):
            directory=self.start(name=edge,max_depth=1)
            real_write,real_save,real_mkdir=ex._write,ex._save,Path.mkdir
            def write(path,value):
                if edge=='plan' and Path(path).name=='plan.json':raise KeyboardInterrupt('before plan creation')
                return real_write(path,value)
            def save(path,state):
                if edge=='claim_save' and state['claimed_cases']==1:raise KeyboardInterrupt('before running frontier save')
                return real_save(path,state)
            def mkdir(path,*args,**kwargs):
                if edge=='mkdir' and path.name=='attempt-000000':raise KeyboardInterrupt('before attempt mkdir')
                return real_mkdir(path,*args,**kwargs)
            with patch.object(ex,'_write',side_effect=write),patch.object(ex,'_save',side_effect=save),patch.object(Path,'mkdir',new=mkdir):
                with self.assertRaises(KeyboardInterrupt):ex.explore(directory,self.runner)
            self.assertEqual(len(list((directory/'claims').glob('claim-*.json'))),1)
            with self.assertRaises(ex.ExploreError):ex.explore(directory,self.runner)
            state=ex.explore(directory,self.runner,recover_interrupted=True)
            self.assertEqual(state['status'],'complete');self.assertEqual(len(state['nodes'][0]['attempts']),2)
            self.assertEqual(state['requested_frames'],4)
            ex.explore(directory,self.runner)

    def test_interruption_retirement_receipt_precedes_pending_frontier_safely(self):
        directory=self.start(max_depth=1)
        def interrupted(parent,plan,case):raise KeyboardInterrupt('owned callback stopped')
        with self.assertRaises(KeyboardInterrupt):ex.explore(directory,interrupted)
        def save(path,state):raise KeyboardInterrupt('after durable retirement before frontier publication')
        with patch.object(ex,'_save',side_effect=save):
            with self.assertRaises(KeyboardInterrupt):ex.explore(directory,self.runner,recover_interrupted=True)
        self.assertTrue((directory/'claims/claim-00000000.interrupted.json').exists())
        state=ex.explore(directory,self.runner,recover_interrupted=True)
        self.assertEqual(state['status'],'complete');self.assertEqual(state['claimed_cases'],2)

    def test_hardlinked_lock_refuses_before_writing_any_target_bytes(self):
        directory=self.start(max_depth=1);target=self.root/'authored-empty.bin';target.write_bytes(b'')
        try:os.link(target,directory/'controller.lock')
        except OSError:self.skipTest('Hardlinks unavailable on this temporary filesystem')
        with self.assertRaises(ex.ExploreError):ex.explore(directory,self.runner)
        self.assertEqual(target.read_bytes(),b'');self.assertEqual(self.calls,[])

    def test_overflow_retained_result_rechecks_raw_pins_without_promoting_failed_work(self):
        directory=self.start(choices=[dict(port=0,mask=i,frames=2) for i in range(2)],
                             max_depth=1,max_identities=1)
        state=ex.explore(directory,self.runner)
        resumed=ex.explore(directory,self.runner,max_cases=0)
        self.assertEqual(resumed['status'],'capped');self.assertEqual(len(resumed['coverage']),1)
        failed=ex._json(state['nodes'][1]['attempts'][0]['receipt']['path'])
        self.assertFalse(failed['execution_qualified'])
        capture=Path(failed['retained_result']['artifacts']['capture']['path'])
        capture.write_bytes(b'changed diagnostic capture')
        with self.assertRaises(ex.ExploreError):ex.explore(directory,self.runner,max_cases=0)
        self.assertEqual(len(self.calls),2)

    def test_normal_exception_keeps_partial_diagnostics_hash_bound_and_failed(self):
        directory=self.start(max_depth=1)
        def failure(parent,plan,case):
            (case/'stderr.log').write_bytes(b'authored guest fault diagnostic')
            (case/'wire.jsonl').write_bytes(b'authored incomplete wire model')
            raise ValueError('authored startup or guest fault')
        state=ex.explore(directory,failure)
        receipt=ex._json(state['nodes'][0]['attempts'][0]['receipt']['path'])
        self.assertEqual(state['status'],'failed');self.assertFalse(receipt['execution_qualified'])
        self.assertEqual({Path(pin['path']).name for pin in receipt['diagnostic_artifacts']},
                         {'plan.json','stderr.log','wire.jsonl'})
        self.assertEqual(ex.explore(directory,failure,max_cases=0)['coverage'],[])
        Path(receipt['diagnostic_artifacts'][0]['path']).write_bytes(b'changed partial evidence')
        with self.assertRaises(ex.ExploreError):ex.explore(directory,failure,max_cases=0)

    def test_memory_ranges_are_bounded_disjoint_and_snapshot_is_quiescent(self):
        bad=[[(True,1)],[(0,0)],[(0x1FFFFF,2)],[(0,8192),(8192,1)],[(0,2),(1,2)],[(0,1),(0,1)],[(i,1) for i in range(65)]]
        for ranges in bad:
            with self.subTest(ranges=ranges),self.assertRaises(ex.ExploreError):
                ex.TCPRunner('descriptor','build',memory_ranges=ranges)
        runner=ex.TCPRunner('descriptor','build',memory_ranges=[(0x100,2),(0x200,1)])
        status=dict(id=1,paused=True,local_paused=False,frame=3,ticks=99,host={'native_steps':5})
        class Client:
            def read_memory_block(self,address,length):return bytes(range(length))
            def call(self,command):return dict(status,id=2)
        case=self.root/'snapshot';case.mkdir()
        evidence=runner._memory(Client(),status,case)
        data=ex._json(evidence['memory']);self.assertTrue(data['read_only'])
        self.assertEqual(data['ranges'],[dict(address=0x100,data='0001'),dict(address=0x200,data='00')])
        class Changed(Client):
            def call(self,command):return dict(status,id=2,ticks=100)
        other=self.root/'unstable';other.mkdir()
        with self.assertRaisesRegex(ex.ExploreError,'Guest changed'):runner._memory(Changed(),status,other)
        self.assertFalse((other/'memory.json').exists())


if __name__=='__main__':unittest.main()
