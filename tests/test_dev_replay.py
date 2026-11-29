"""Authored callback models test replay policy, not guest execution or TAS sync."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import replay_inputs as ri
from scripts import dev_replay as replay
from scripts import dev_explore as ex


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'authored.pce';self.source.write_bytes(b'\xEA'*8192)
        self.recording=self.root/'input.json'
        ri.write_recording(ri.make_recording(self.source,[dict(frames=4,masks=[0])]),self.recording)
        self.seed=self.root/'seed.pcec';self.seed.write_text(json.dumps(dict(frame=0,ticks=0,native_steps=0,interpreter_steps=0)))
        self.artifact=self.root/'package.model';self.artifact.write_bytes(b'authored package model')
        identity=patch.object(ex.project,'source_identity',return_value={'revision':'authored'})
        sources=patch.object(ex,'_sources',return_value={'authored':'controller'})
        helpers=patch.object(replay,'_helpers',return_value={'authored':'replay'})
        for p in (identity,sources,helpers):p.start();self.addCleanup(p.stop)
        self.binding=dict(schema=1,sdk={'revision':'authored'},helpers={'authored':'controller'},
            package={'files':{'cartridge':ri.load_recording(self.recording)['source']['sha256']}},artifacts=[ex._pin(self.artifact)])
        self.calls=[]

    def start(self,name='sweep',**options):
        directory=self.root/name
        values=dict(baseline_frames=2,seed_interval_frames=1,trials_per_cohort=1,chunk_frames=1,
                    min_frames=2,stagnation_frames=1,max_frames=4,max_wall_seconds=10)
        values.update(options)
        replay.initialize(directory,binding=self.binding,seed_checkpoint=self.seed,recording_path=self.recording,**values)
        return directory

    def runner(self,parent,recording,request,known,case):
        self.calls.append(copy.deepcopy(request));base=json.loads(Path(parent).read_bytes())
        origin=dict(sha256=ex._pin(parent)['sha256'],**base)
        before=dict(frame=base['frame'],ticks=base['ticks'],paused=True,local_paused=False,
            host=dict(native_steps=base['native_steps'],interpreter_steps=base['interpreter_steps'],
                checkpoint=dict(resumed=True,origin=origin,window=dict(ticks=0,native_steps=0,interpreter_steps=0),
                                audio_origin=dict(pending_pcm_frames=0,source_wav_frames=0))))
        chunks=[];saved=[];frames=0;last=0
        pc=0xE000 if request['kind']=='baseline' else 0xE001+ri.COHORTS.index(request['cohort'])
        key=(pc,(0,248,0,0,0,0,0,0),(0xEA,));sources=[]
        while True:
            reason=('recording_end' if frames==request['frames'] else None) if request['kind']=='baseline' else replay.stop_reason(frames,float(frames),last,request['limits'])
            if reason:break
            count=1;offset=request['recording_start']+frames;frames+=count
            runs=(ri.slice_runs(recording,offset,count) if request['kind']=='baseline' else
                  ri.generate_runs(recording,cohort=request['cohort'],seed=request['seed'],start_frame=offset,frames=count,hold_frames=request['limits']['hold_frames']))
            added=[]
            if not sources:
                row=dict(source_id=0,pc=pc,mpr=list(key[1]),physical=[pc&8191],data=[0xEA],native_hits=1,interpreted_hits=0)
                added=[row];sources.append(row)
            novel={key}-known;known.update(novel)
            if novel:last=frames
            summary=dict(schema=1,runtime_abi=29,enabled=True,capacity=16,identity_count=1,complete=True,
                retired_instructions=frames,native_instructions=frames,interpreted_instructions=0,
                retained_native_instructions=frames,retained_interpreted_instructions=0,dropped_instructions=0,unreadable_instructions=0,
                checkpoint_origin=origin,window=dict(requested_start_frame=0,started=True,
                    actual_start_frame=base['frame'],actual_start_ticks=base['ticks'],native_steps_before=base['native_steps'],
                    interpreter_steps_before=base['interpreter_steps'],current_frame=base['frame']+frames,
                    current_ticks=base['ticks']+frames*3,current_native_steps=base['native_steps']+frames,
                    current_interpreter_steps=base['interpreter_steps']))
            chunks.append(dict(index=len(chunks),frames=count,elapsed_seconds=float(frames),runs=runs,
                               summary=summary,sources=added,new_keys=len(novel)))
            status=copy.deepcopy(before);status['frame']+=frames;status['ticks']+=frames*3
            status['host']['native_steps']+=frames
            status['host']['checkpoint']['window']=dict(ticks=frames*3,native_steps=frames,interpreter_steps=0)
            if request['kind']=='baseline' and (frames%request['seed_interval_frames']==0 or frames==request['frames']):
                saved.append(self.save(case,status,request['recording_start']+frames,'seed-%d.pcec'%frames))
        if request['kind']=='trial':saved.append(self.save(case,status,request['recording_start']+frames,'final.pcec'))
        capture=dict(schema=1,runtime_abi=29,capacity=16,dropped_instructions=0,unreadable_instructions=0,
            retired_instructions=frames,complete=True,checkpoint_origin=origin,
            observations=[dict(pc=pc,mpr=list(key[1]),physical=[pc&8191],data=[0xEA],native_hits=frames,interpreted_hits=0)])
        cp=case/'capture.json';cp.write_text(json.dumps(capture))
        final=case/'final.json';final.write_text(json.dumps(dict(stop='dev_quit',native_steps=status['host']['native_steps'],
                    interpreter_steps=status['host']['interpreter_steps'],guard_misses=0)))
        trace=case/'chunks.jsonl';trace.write_bytes(b''.join(ex._encoded(c) for c in chunks))
        return dict(before=before,status=status,capture=str(cp),final_report=str(final),checkpoint=saved[-1]['checkpoint']['path'],
            chunk_trace=ex._pin(trace),chunk_count=len(chunks),saved=saved,stop_reason=reason,elapsed_seconds=float(frames),natural_quit=True,evidence=dict(chunks=str(trace)))

    @staticmethod
    def save(case,status,offset,name):
        p=case/name;payload={k:status[k] for k in ('frame','ticks')}
        payload.update({k:status['host'][k] for k in ('native_steps','interpreter_steps')})
        p.write_text(json.dumps(payload))
        return dict(checkpoint=dict(path=str(p),input_frame=offset,
            metadata=dict(sha256=ex._pin(p)['sha256'],**payload)),status=copy.deepcopy(status))

    def test_seed_bank_three_cohorts_and_completed_resume(self):
        directory=self.start();state=replay.run(directory,self.runner)
        self.assertEqual(state['status'],'complete');self.assertEqual(state['accepted_trials'],9)
        self.assertEqual([s['input_frame'] for s in state['seeds']],[0,1,2])
        self.assertEqual(len(state['coverage']),4);self.assertEqual(len(self.calls),10)
        self.assertEqual(state['charged_frame_allowance'],2+9*4)
        self.assertEqual(state['accepted_frames'],2+9*2)
        self.assertTrue(all(r['stop_reason']=='stagnation' for r in state['results'][1:]))
        self.assertTrue(all(r['imported_work_is_fresh'] is False for r in state['results']))
        replay.run(directory,lambda *a:self.fail('Completed resume ran new guest'))
        self.assertEqual(len(self.calls),10)

    def test_movie_stagnation_flags_a_lost_movie_without_cutting_it(self):
        # The authored baseline finds its only new code in frame 1, then idles.
        flagged=replay.run(self.start('flagged',movie_stagnation_frames=1),self.runner)
        report=flagged['results'][0]['movie_stagnation']
        self.assertEqual(report['stretches'],[[1,2]]);self.assertTrue(report['probably_desynced'])
        self.assertEqual((report['threshold_frames'],report['longest_frames']),(1,1))
        self.assertEqual(flagged['results'][0]['stop_reason'],'recording_end')  # the movie still ran to the end
        self.assertEqual(flagged['status'],'complete');self.assertEqual(flagged['accepted_trials'],9)
        quiet=replay.run(self.start('quiet',movie_stagnation_frames=5),self.runner)['results'][0]['movie_stagnation']
        self.assertEqual(quiet['stretches'],[]);self.assertFalse(quiet['probably_desynced'])
        self.assertTrue(all('movie_stagnation' not in r for r in flagged['results'][1:]))
        default=json.loads((self.start('default')/'config.json').read_bytes())
        self.assertEqual(default['movie_stagnation_frames'],36000)
        for bad in (0,True,replay.MAX_FRAMES+1):
            with self.subTest(bad=bad),self.assertRaises(ValueError):self.start(f'bad{bad}',movie_stagnation_frames=bad)

    def test_failed_receipt_carries_the_hosts_own_last_stderr_line(self):
        def refused(parent,recording,request,known,case):
            (case/'stderr.log').write_bytes(b'PCE_DEV_PORT=1\ncheckpoint identity mismatch\n\n')
            raise ConnectionResetError('forcibly closed')
        directory=self.start('refused');state=replay.run(directory,refused)
        self.assertEqual(state['status'],'failed')
        reason=json.loads((directory/'cases'/'attempt-00000000'/'receipt.json').read_bytes())['reason']
        self.assertEqual(reason,'ConnectionResetError: forcibly closed | host stderr: checkpoint identity mismatch')
        self.assertEqual(replay._failure_reason(directory,state),reason)
        silent=self.start('silent');state=replay.run(silent,lambda *args:(_ for _ in ()).throw(ValueError('no host')))
        self.assertEqual(replay._failure_reason(silent,state),'ValueError: no host')

    def test_experiments_without_movie_stagnation_still_validate_and_omit_it(self):
        directory=self.start('legacy');config=json.loads((directory/'config.json').read_bytes())
        config.pop('movie_stagnation_frames');replay._config(config)
        _,request=replay._request(config,replay._initial(config),0)
        self.assertNotIn('movie_stagnation_frames',request)
        self.assertIsNone(replay.movie_stagnation([[0,10]],None))
        self.assertEqual(replay.movie_stagnation([],7),dict(threshold_frames=7,longest_frames=0,stretches=[],
            probably_desynced=False,meaning=replay.movie_stagnation([],7)['meaning']))

    def test_default_four_each_is_twelve_trials_per_seed(self):
        directory=self.start(seed_interval_frames=2,trials_per_cohort=4)
        state=replay.run(directory,self.runner)
        self.assertEqual(state['accepted_trials'],24)
        self.assertEqual([r['cohort'] for r in self.calls[1:]].count('random_no_menu'),8)

    def test_invocation_limit_does_not_change_immutable_schedule(self):
        directory=self.start();part=replay.run(directory,self.runner,max_trials=1)
        self.assertEqual(part['accepted_trials'],1);self.assertEqual(part['status'],'pending')
        state=replay.run(directory,self.runner)
        self.assertEqual(state['accepted_trials'],9)

    def test_wrong_source_refuses_before_creating_sweep(self):
        self.binding['package']['files']['cartridge']='f'*64
        with self.assertRaisesRegex(ValueError,'Recording source'):self.start()
        self.assertFalse((self.root/'sweep').exists())

    def test_original_chunk_trace_and_complete_file_closure_are_rechecked(self):
        for kind in ('trace','extra','result'):
            directory=self.start(kind);replay.run(directory,self.runner,max_trials=0)
            case=directory/'cases/attempt-00000000'
            if kind=='trace':
                p=case/'chunks.jsonl';p.write_bytes(p.read_bytes().replace(b'elapsed_seconds',b'elapsed_secondx'))
            elif kind=='result':
                p=case/'result.json';p.write_bytes(p.read_bytes()+b' ')
            else:(case/'new-owner.file').write_text('Do not adopt')
            with self.assertRaises(ValueError):replay.run(directory,self.runner)

    def test_failed_partial_capture_remains_failed_and_hash_bound(self):
        directory=self.start()
        def failure(parent,recording,request,known,case):
            (case/'partial.capture').write_bytes(b'not complete');raise ValueError('Authored failure')
        failed=replay.run(directory,failure)
        self.assertEqual(failed['status'],'failed');self.assertEqual(failed['coverage'],[])
        partial=directory/'cases/attempt-00000000/partial.capture';partial.write_bytes(b'changed')
        with self.assertRaises(ValueError):replay.run(directory,self.runner)

    def test_interrupted_claim_requires_retirement_and_uses_new_attempt(self):
        directory=self.start()
        def interrupt(parent,recording,request,known,case):
            (case/'partial.log').write_text('incomplete');raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):replay.run(directory,interrupt)
        with self.assertRaisesRegex(ValueError,'explicit recovery'):replay.run(directory,self.runner)
        state=replay.run(directory,self.runner,max_trials=0,recover_interrupted=True)
        self.assertEqual(state['attempts'],2);self.assertEqual(state['charged_frame_allowance'],4)
        self.assertTrue((directory/'cases/attempt-00000000/partial.log').exists())
        self.assertEqual(state['status'],'pending')

    def test_mutable_projection_cannot_forge_executed_coverage(self):
        directory=self.start();replay.run(directory,self.runner,max_trials=0)
        p=directory/'state.json';v=json.loads(p.read_bytes());v['coverage']=[[123,[0]*8,[234]]];p.write_text(json.dumps(v))
        state=replay.run(directory,self.runner,max_trials=0)
        self.assertEqual(state['coverage'],[[0xE000,[0,248,0,0,0,0,0,0],[0xEA]]])

    def test_wall_minimum_and_hard_caps_have_distinct_stopping_reasons(self):
        limits=dict(chunk_frames=10,min_frames=10,stagnation_frames=5,max_frames=100,
                    min_wall_seconds=300,max_wall_seconds=330,max_identities=10,hold_frames=3)
        self.assertIsNone(replay.stop_reason(10,299.99,0,limits))
        self.assertEqual(replay.stop_reason(10,300.01,0,limits),'stagnation')
        self.assertEqual(replay.stop_reason(100,5,0,limits),'max_frames')
        self.assertEqual(replay.stop_reason(10,330,0,limits),'max_wall_seconds')

    def test_impossible_chunk_extent_and_overlapping_config_refuse_before_output(self):
        with self.assertRaises(ValueError):self.start(max_frames=1000000,chunk_frames=1)
        self.assertFalse((self.root/'sweep').exists())

    def test_final_stop_decision_wall_can_cross_minimum_after_last_chunk(self):
        directory=self.start(min_wall_seconds=2.5)
        def delayed(parent,recording,request,known,case):
            result=self.runner(parent,recording,request,known,case)
            if request['kind']=='trial':
                # Final serialization/checkpoint work crosses the wall minimum;
                # retained per-chunk timestamps must not be rewritten to match.
                result['elapsed_seconds']=3.5
            return result
        state=replay.run(directory,delayed,max_trials=1)
        self.assertEqual(state['status'],'pending')
        self.assertEqual(state['results'][-1]['elapsed_seconds'],3.5)
        self.assertEqual(state['results'][-1]['last_novel_frame'],1)

    def test_nested_receipt_file_is_in_failed_artifact_closure(self):
        directory=self.start()
        def failure(parent,recording,request,known,case):
            nested=case/'nested';nested.mkdir();(nested/'receipt.json').write_text('original')
            raise ValueError('authored failure')
        self.assertEqual(replay.run(directory,failure)['status'],'failed')
        (directory/'cases/attempt-00000000/nested/receipt.json').write_text('modified')
        with self.assertRaises(ValueError):replay.run(directory,self.runner)

    def test_final_checkpoint_counter_mismatch_is_not_admitted(self):
        directory=self.start()
        def wrong(parent,recording,request,known,case):
            result=self.runner(parent,recording,request,known,case)
            result['status']['host']['native_steps']+=1
            result['status']['host']['checkpoint']['window']['native_steps']+=1
            return result
        state=replay.run(directory,wrong)
        self.assertEqual(state['status'],'failed');self.assertEqual(state['coverage'],[])

    def test_checkpoint_save_releases_all_five_ports(self):
        status=dict(paused=True,local_paused=False)
        calls=[]
        class Client:
            def call(self,method,**kwargs):
                calls.append((method,kwargs))
                return dict(ok=True,checkpoint={}) if method=='save_checkpoint' else status
        with patch.object(replay,'_saved'):
            replay.ReplayTCPRunner._save(Client(),self.root,'authored.pcec',0)
        self.assertEqual(calls[:5],[('set_input',dict(port=n,mask=0)) for n in range(5)])

    def test_byte_variants_are_distinct_executed_keys(self):
        original=dict(pc=0xE000,mpr=[0,248,0,0,0,0,0,0],data=[0xEA])
        variant=dict(original,data=[0x18])
        self.assertNotEqual(replay._key(original),replay._key(variant))

    def test_streams_original_trace_over_64mib_with_overlap_and_detects_mutation(self):
        recording=ri.make_recording(self.source,[dict(frames=1,masks=[0]*5)])
        timeline=ri.InputTimeline(recording);count=2500;extent=count*600
        limits=dict(chunk_frames=600,min_frames=1,stagnation_frames=10000000,max_frames=extent,
                    min_wall_seconds=0,max_wall_seconds=10,max_identities=16,hold_frames=1)
        request=dict(kind='trial',recording_start=0,frames=extent,cohort='random',seed=19,limits=limits)
        origin=dict(sha256='a'*64,frame=0,ticks=0,native_steps=0,interpreter_steps=0)
        source=dict(source_id=0,pc=0xE000,mpr=[0,248,0,0,0,0,0,0],physical=[0],data=[234],
                    native_hits=1,interpreted_hits=0)
        path=self.root/'large-original.jsonl'
        with path.open('xb') as stream:
            for index in range(count):
                frames=(index+1)*600
                summary=dict(schema=1,runtime_abi=29,enabled=True,capacity=16,identity_count=1,complete=True,
                    retired_instructions=frames,native_instructions=frames,interpreted_instructions=0,
                    retained_native_instructions=frames,retained_interpreted_instructions=0,
                    dropped_instructions=0,unreadable_instructions=0,checkpoint_origin=origin,
                    window=dict(requested_start_frame=0,started=True,actual_start_frame=0,actual_start_ticks=0,
                        native_steps_before=0,interpreter_steps_before=0,current_frame=frames,
                        current_ticks=frames*3,current_native_steps=frames,current_interpreter_steps=0))
                row=dict(index=index,frames=600,elapsed_seconds=(index+1)/1000,
                    runs=timeline.generate_runs(cohort='random',seed=19,start_frame=index*600,frames=600,hold_frames=1),
                    summary=summary,sources=[source] if index==0 else [],new_keys=1 if index==0 else 0)
                stream.write(ex._encoded(row))
        self.assertGreater(path.stat().st_size,64*1024*1024)
        bound=ex._pin(path)
        type(self).large_evidence=dict(original_bytes=bound['size_bytes'],original_sha256=bound['sha256'],chunks=count,frames_per_case=extent)
        final=dict(retired_instructions=extent,observations=[dict(source,native_hits=extent)])
        first=replay._novelty(replay._stream_chunks(bound),set(),final,request,recording)
        self.assertEqual(first[0],extent);self.assertEqual(first[4],count);self.assertEqual(len(first[3]),1)
        # Independent overlapping case: all raw hit counts retained, no fresh keys.
        with path.open('r+b') as stream:
            prefix=stream.readline();changed=prefix.replace(b'"new_keys":1',b'"new_keys":0')
            self.assertEqual(len(prefix),len(changed));stream.seek(0);stream.write(changed)
        overlap=ex._pin(path)
        second=replay._novelty(replay._stream_chunks(overlap),set(first[3]),final,request,recording)
        self.assertEqual(second[0],extent);self.assertEqual(second[3],first[3]);self.assertEqual(second[2],0)
        type(self).large_evidence.update(overlap_sha256=overlap['sha256'],union_identities=1,first_novelty_frame=first[2],overlap_novelty_frame=second[2])
        with self.assertRaises(ValueError):list(replay._stream_chunks(bound))

    def test_compact_case_receipts_and_projection_omit_repeated_source_rows(self):
        directory=self.start();state=replay.run(directory,self.runner)
        for result in state['results']:
            self.assertNotIn('chunks',result);self.assertNotIn('source_keys',result)
            self.assertIn('chunk_count',result)
        raw=json.loads((directory/'cases/attempt-00000000/result.json').read_bytes())
        self.assertNotIn('chunks',raw);self.assertIn('chunk_trace',raw)
        self.assertEqual(len(state['coverage']),4)

    def test_schema_one_is_not_reinterpreted_as_new_experiment(self):
        directory=self.start();path=directory/'config.json'
        value=json.loads(path.read_bytes());value['schema']=1;value['format']='pce-checkpoint-replay-1'
        path.write_bytes(ex._encoded(value))
        with self.assertRaises(ValueError):replay.run(directory,self.runner)

    def test_streamed_state_writer_is_bounded_exclusive_and_preserves_failed_partial(self):
        path=self.root/'state.json'
        value=dict(format=replay.FORMAT,schema=2,coverage=[[1,[0]*8,[234]]],results=[])
        replay._write_state(path,value)
        self.assertEqual(replay._read_state(path),value)
        with self.assertRaises(FileExistsError):replay._write_state(path,value)
        partial=self.root/'oversized-state.json'
        with patch.object(replay,'STATE_MAX_BYTES',16),self.assertRaises(ValueError):
            replay._write_state(partial,value)
        self.assertTrue(partial.exists())
        with self.assertRaises(ValueError):replay._read_state(partial)

    def test_stream_hash_growth_rejects_after_pinned_extent_without_following_writer(self):
        path=self.root/'growing.bin';path.write_bytes(b'x'*(1024*1024+8));bound=ex._pin(path)
        original_open=Path.open;calls=[]
        class GrowingReader:
            def __init__(self,stream):self.stream=stream
            def __enter__(self):return self
            def __exit__(self,*args):return self.stream.__exit__(*args)
            def read(self,size):
                calls.append(size);raw=self.stream.read(size)
                with original_open(path,'ab') as writer:writer.write(b'new bytes'*128000)
                return raw
        def opened(target,*args,**kwargs):
            stream=original_open(target,*args,**kwargs)
            return GrowingReader(stream) if target==path and args and args[0]=='rb' else stream
        with patch.object(Path,'open',opened),self.assertRaisesRegex(ValueError,'grew beyond pinned'):
            replay._stream_hash(bound)
        self.assertEqual(calls,[1024*1024,9])

    def test_trace_growth_is_rejected_before_any_unpinned_row_is_yielded(self):
        path=self.root/'trace-growth.jsonl';path.write_bytes(ex._encoded(dict(authored=1)));bound=ex._pin(path)
        original_open=Path.open;opens=0;reads=[]
        class GrowingLines:
            def __init__(self,stream):self.stream=stream
            def __enter__(self):return self
            def __exit__(self,*args):return self.stream.__exit__(*args)
            def readline(self,size):
                reads.append(size);raw=self.stream.readline(size)
                if len(reads)==1:
                    with original_open(path,'ab') as writer:writer.write(ex._encoded(dict(unpinned=2)))
                return raw
        def opened(target,*args,**kwargs):
            nonlocal opens
            stream=original_open(target,*args,**kwargs)
            if target==path and args and args[0]=='rb':
                opens+=1
                if opens==2:return GrowingLines(stream)
            return stream
        with patch.object(Path,'open',opened):
            rows=replay._stream_chunks(bound)
            self.assertEqual(next(rows),dict(authored=1))
            with self.assertRaisesRegex(ValueError,'grew beyond pinned'):next(rows)
        self.assertEqual(reads,[bound['size_bytes']+1,1])

    def test_streaming_pins_and_state_schema_reject_boolean_and_malformed_types(self):
        path=self.root/'one.bin';path.write_bytes(b'x');bound=ex._pin(path)
        for bad in (dict(bound,size_bytes=True),dict(bound,size_bytes=-1),
                    dict(bound,sha256='A'*64),dict(bound,sha256=True),dict(bound,size_bytes=2**40)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):replay._stream_hash(bad)
        state=self.root/'wrong-state.json';state.write_bytes(ex._encoded(dict(format=replay.FORMAT,schema=2.0)))
        with self.assertRaises(ValueError):replay._read_state(state)

    def test_partial_projection_requires_explicit_recovery_and_preserves_exact_bytes(self):
        directory=self.start();replay.run(directory,self.runner,max_trials=0)
        partial=directory/'state.next.json';original=b'{"format":"pce-checkpoint-replay-2","coverage":['
        partial.write_bytes(original)
        with self.assertRaisesRegex(ValueError,'explicit recovery'):replay.run(directory,self.runner,max_trials=0)
        state=replay.run(directory,self.runner,max_trials=0,recover_interrupted=True)
        self.assertEqual(state['accepted_trials'],0);self.assertEqual(len(state['coverage']),1)
        preserved=directory/'interrupted-projection-00000000.json'
        self.assertEqual(preserved.read_bytes(),original)
        receipt=json.loads((directory/'interrupted-projection-00000000.receipt.json').read_bytes())
        self.assertEqual(receipt['original']['sha256'],ex._pin(preserved)['sha256'])
        preserved.write_bytes(original+b'changed')
        with self.assertRaises(ValueError):replay.run(directory,self.runner,max_trials=0)

    def test_missing_initial_projection_recovers_only_explicitly_from_valid_config(self):
        directory=self.start();(directory/'state.json').unlink()
        with self.assertRaisesRegex(ValueError,'explicit recovery'):replay.run(directory,self.runner,max_trials=0)
        state=replay.run(directory,self.runner,max_trials=0,recover_interrupted=True)
        self.assertEqual(state['attempts'],1);self.assertEqual(state['accepted_frames'],2)
        self.assertEqual(len(state['coverage']),1)

    def test_invalid_projection_recovery_cannot_hide_changed_authoritative_claim(self):
        directory=self.start();replay.run(directory,self.runner,max_trials=0)
        (directory/'state.next.json').write_bytes(b'{partial')
        claim=directory/'claims/claim-00000000.json';value=json.loads(claim.read_bytes());value['job']=23
        claim.write_bytes(ex._encoded(value))
        with self.assertRaisesRegex(ValueError,'reconstructed history'):
            replay.run(directory,self.runner,max_trials=0,recover_interrupted=True)
        self.assertEqual((directory/'interrupted-projection-00000000.json').read_bytes(),b'{partial')

    def test_truncated_published_projection_is_archived_before_authoritative_reconstruction(self):
        directory=self.start();replay.run(directory,self.runner,max_trials=0)
        (directory/'state.json').write_bytes(b'{partial-published')
        with self.assertRaisesRegex(ValueError,'explicit recovery'):replay.run(directory,self.runner,max_trials=0)
        state=replay.run(directory,self.runner,max_trials=0,recover_interrupted=True)
        self.assertEqual(state['accepted_frames'],2)
        self.assertEqual((directory/'interrupted-projection-00000000.json').read_bytes(),b'{partial-published')


if __name__=='__main__':unittest.main()
