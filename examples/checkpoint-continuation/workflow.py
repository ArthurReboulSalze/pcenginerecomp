"""Reproduce an audited additive-module continuation without retail media or GPU."""
import argparse
from contextlib import contextmanager, nullcontext
from functools import wraps
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from examples.widescreen.workflow import session
from pcerecomp import checkpoint_continuation as continuation, project
from pcerecomp.capture import load_capture
from pcerecomp.verification_epoch import verified_input_epoch, current_epoch

fixture_spec=importlib.util.spec_from_file_location('continuation_fixture',Path(__file__).with_name('fixture.py'))
fixture=importlib.util.module_from_spec(fixture_spec);fixture_spec.loader.exec_module(fixture)


def require(ok,message):
    if not ok:raise ValueError(message)


@contextmanager
def lowering_counters():
    """Single-threaded observation wrappers; every wrapped call runs unchanged."""
    from pcerecomp import emitter, history, snapshots
    counts=dict(actual_emitter_calls=0,emitter_entrypoints={},snapshot_raw_reads=0,
        snapshot_raw_bytes=0,snapshot_revalidate_calls=0,snapshot_revalidated_paths=0,
        history_raw_reads=0,history_raw_bytes=0,history_revalidate_calls=0,
        history_revalidated_paths=0)
    originals=[]
    def install(owner,name,wrapper):
        originals.append((owner,name,getattr(owner,name)));setattr(owner,name,wrapper)
    try:
        for name in ('emit_capture','emit_history','emit_observation_profile','emit_declarations'):
            original=getattr(emitter,name)
            @wraps(original)
            def emission(*args,_original=original,_name=name,**kwargs):
                counts['actual_emitter_calls']+=1
                counts['emitter_entrypoints'][_name]=counts['emitter_entrypoints'].get(_name,0)+1
                return _original(*args,**kwargs)
            install(emitter,name,emission)
        original_read=snapshots._read
        @wraps(original_read)
        def read(*args,**kwargs):
            result=original_read(*args,**kwargs)
            counts['snapshot_raw_reads']+=1;counts['snapshot_raw_bytes']+=result[0].snapshot.size_bytes
            return result
        install(snapshots,'_read',read)
        original_revalidate=snapshots.SnapshotStore.revalidate
        @wraps(original_revalidate)
        def revalidate(store):
            counts['snapshot_revalidate_calls']+=1
            result=original_revalidate(store)
            counts['snapshot_revalidated_paths']+=len(store.bindings())
            return result
        install(snapshots.SnapshotStore,'revalidate',revalidate)
        original_history_read=history._read
        @wraps(original_history_read)
        def history_read(*args,**kwargs):
            result=original_history_read(*args,**kwargs)
            counts['history_raw_reads']+=1;counts['history_raw_bytes']+=result[1].size_bytes
            return result
        install(history,'_read',history_read)
        original_history_revalidate=history.AdmittedHistory.revalidate
        @wraps(original_history_revalidate)
        def history_revalidate(admitted):
            counts['history_revalidate_calls']+=1
            result=original_history_revalidate(admitted)
            counts['history_revalidated_paths']+=len(admitted.artifact_bindings)
            return result
        install(history.AdmittedHistory,'revalidate',history_revalidate)
        yield counts
    finally:
        for owner,name,original in reversed(originals):setattr(owner,name,original)


def _lowering_bindings(fixtures):
    result={}
    for name,row in fixtures.items():
        checked=project.verify(row['descriptor']);manifest=project._module_manifest(checked['files']['module_manifest'])
        paths={Path(row['descriptor']).resolve(),Path(row['observations']).resolve(),*checked['files'].values()}
        result[name]=dict(descriptor=str(Path(row['descriptor']).resolve()),observations=str(Path(row['observations']).resolve()),
            inputs={str(path):project.sha256(path) for path in sorted(paths)},
            native_instructions_emitted=manifest['native_instructions_emitted'],
            options=dict(excluded_physical_ranges=manifest['excluded_physical_ranges'],partition_size=manifest['partition_size'],
                partitioned=manifest['partitioned'],partition_layout=manifest.get('partition_layout','balanced'),
                native_span='native_span' in manifest,operand_sharing='operand_sharing' in manifest))
    return result


def benchmark_lowering(fixtures,output,*,fresh_gate):
    """Compare real uncached/cached lowering with the same parsed-project scope.

    There are no compiler or guest processes. The uncached baseline is the
    original complete lowering gate, not a mocked proof or consumer bypass.
    Each AB/BA phase owns and closes a fresh epoch before the next phase.
    """
    require(current_epoch() is None,'Lowering benchmark must start outside an active epoch')
    require(callable(fresh_gate),'The producer SDK must expose its original complete fresh lowering gate')
    require(set(fixtures)=={'source','destination'},'Benchmark requires source and destination graphs')
    output=Path(output);require(not output.exists() and output.parent.is_dir(),'Benchmark requires a new report file')
    record=dict(schema=1,passed=False,tool_before=project.source_identity(ROOT),bindings_before=_lowering_bindings(fixtures),phases=[],
        scope='Read-only authored graph lowering benchmark; no compiler, guest work, runtime/retail speed or migration qualification')
    expected={};started=time.perf_counter_ns()
    try:
        # Same parsed-project reuse on both sides isolates the new lowering
        # proof reuse. A separate standalone diagnostic also records old use.
        modes=(('fresh-1','fresh',True),('scoped-1','scoped',True),('scoped-2','scoped',True),('fresh-2','fresh',True),
               ('standalone','scoped',False))
        for label,mode,scoped in modes:
            requests=[];phase_start=time.perf_counter_ns()
            with lowering_counters() as counters:
                def execute():
                    for repetition in range(2):
                        for name in ('source','destination'):
                            row=fixtures[name];checked=project.verify(row['descriptor'])
                            arguments=continuation._catalogue_arguments(checked,row['observations'])
                            gate=fresh_gate if mode=='fresh' else continuation._reemit
                            proof=gate(checked,row['observations'],arguments)
                            digest=continuation._digest(proof)
                            if name in expected:require(digest==expected[name],'Fresh/scoped lowering proofs differ')
                            else:expected[name]=digest
                            requests.append(dict(role=name,repetition=repetition,proof_sha256=digest))
                if scoped:
                    with verified_input_epoch():execute()
                else:execute()
            require(current_epoch() is None,'Benchmark capability escaped its operation')
            actual=counters['actual_emitter_calls'];wanted=2 if scoped and mode=='scoped' else 4
            require(actual==wanted,'Unexpected number of real emitter invocations')
            require(counters['snapshot_raw_reads']+counters['history_raw_reads']>0
                    and counters['snapshot_revalidate_calls']+counters['history_revalidate_calls']>0,
                    'Raw input checks were not observed')
            record['phases'].append(dict(label=label,mode=mode,shared_project_epoch=scoped,elapsed_ns=time.perf_counter_ns()-phase_start,
                lowering_requests=len(requests),actual_emitter_calls=actual,reused_lowering_requests=len(requests)-actual,
                metrics=counters,requests=requests))
        record['bindings_after']=_lowering_bindings(fixtures);record['tool_after']=project.source_identity(ROOT)
        require(record['bindings_before']==record['bindings_after'] and record['tool_before']==record['tool_after'],'Benchmark inputs changed')
        record.update(passed=True,metrics_scope='Separate snapshot and history counters cover their actual readers/revalidations, not all filesystem I/O. A raw read can be observed by both channels if their implementations delegate. Observation wrappers always call the original functions; timings include their overhead.',
            timing_scope='Sequential AB/BA observations for these exact authored graphs; no general speedup, consumer build-time or gameplay throughput claim')
    except BaseException as error:
        record['error']=dict(type=type(error).__name__,message=str(error));raise
    finally:
        record['elapsed_ns']=time.perf_counter_ns()-started
        with output.open('x',encoding='utf-8',newline='\n') as stream:json.dump(record,stream,indent=2);stream.write('\n')
    return record


def qualify(output,toolchain_root,*,source_producer='cache',destination_producer='cache',lowering_benchmark=False,history_inputs=0):
    require(type(lowering_benchmark) is bool,'Lowering benchmark selection must be boolean')
    require(source_producer in ('cache','recovery') and destination_producer in ('cache','recovery'),
            'Unsupported build producer')
    output=Path(output).absolute();output.mkdir(parents=True,exist_ok=False)
    producers=('examples/checkpoint-continuation/workflow.py','examples/checkpoint-continuation/fixture.py',
               'examples/widescreen/workflow.py','scripts/dev_client.py','scripts/dev_journal.py')
    report=dict(schema=1,passed=False,tool=project.source_identity(ROOT),
        producer_sources={name:project.sha256(ROOT/name) for name in producers},
        build_producers=dict(source=source_producer,destination=destination_producer),
        scope='Authored same-SDK additive-module checkpoint continuation; no retail, hardware or campaign claim')
    started=time.monotonic()
    try:
        fixtures=fixture.prepare_fixture(output/'inputs',history_inputs=history_inputs)
        if history_inputs:
            report['history_fixture']=dict(schema=3,source_originals=history_inputs,
                destination_originals=history_inputs+1,input_execution_evidence=False,
                scope='Authored capture-format models; their historical counts are synthetic input data, separate from actual TCP retirements')
        bundle=Path(toolchain_root).resolve(strict=True);cache=output/'cache';cache.mkdir()
        for name,row in fixtures.items():
            row['build']=output/(name+'-build')
            producer=report['build_producers'][name]
            arguments=dict(cache_root=cache,cache_toolchain_root=bundle) if producer=='cache' else dict(
                recoverable=True,recovery_toolchain_root=bundle)
            row['build_receipt']=project.build(row['descriptor'],row['build'],generator='Ninja',
                cmake_args=['-DCMAKE_CXX_COMPILER='+str(bundle/'bin/clang++.exe'),
                            '-DCMAKE_MAKE_PROGRAM='+str(bundle/'bin/ninja.exe')],**arguments)
            if producer=='cache':
                require(row['build_receipt']['cache']['hit'] is False,'Expected newly compiled audited cache miss')
            else:
                require(type(row['build_receipt']['recovery']['resumed']) is bool,'Expected audited recovery receipt')
            row['build_receipt_sha256']=project.sha256(row['build']/'build-receipt.json')
        report['build_receipts']={name:row['build_receipt_sha256'] for name,row in fixtures.items()}
        if lowering_benchmark:
            report['lowering_benchmark']=benchmark_lowering(fixtures,output/'lowering-benchmark.json',fresh_gate=continuation._reemit_fresh)
        old,new=fixtures['source'],fixtures['destination']
        report['build_seconds']=time.monotonic()-started
        checkpoints=output/'checkpoints';checkpoints.mkdir()
        runs=output/'runs';runs.mkdir()
        environment=dict(os.environ,SDL_VIDEODRIVER='dummy',SDL_RENDER_DRIVER='software',SDL_AUDIODRIVER='dummy')
        seed_argv=project.prepare_launch(old['descriptor'],old['build'],dev_port=0,start_paused=True,
            checkpoint_dir=checkpoints,reference_enabled=True)['command']
        with session(seed_argv+['--audio-out',str(runs/'prefix.wav')],runs,'seed',environment) as client:
            client.advance(1)
            report['seed']=client.call('save_checkpoint',name='seed.pcec')['checkpoint']
        require(report['seed']['pending_pcm_frames']>0 and report['seed']['source_wav_frames']>0,
                'Expected nonempty imported PCM and WAV history')
        admission_started=time.monotonic()
        with (lowering_counters() if lowering_benchmark else nullcontext(None)) as admission_metrics:
            admission=continuation.create_continuation(old['descriptor'],old['build'],new['descriptor'],new['build'],
                old['observations'],new['observations'],checkpoints,'seed.pcec',output/'admission',reference_enabled=True)
        require(current_epoch() is None,'Continuation admission capability escaped into guest execution')
        if admission_metrics is not None:
            require(admission_metrics['actual_emitter_calls']==2,'Admission did not freshly lower both producer graphs exactly once')
            report['admission_lowering_metrics']=admission_metrics
        report['admission_seconds']=time.monotonic()-admission_started
        report['admission_receipt_sha256']=project.sha256(output/'admission/receipt.json')
        rows={};source_counts={}
        for role in ('source','native','repeat','reference'):
            launch_started=time.monotonic()
            capture_path=runs/(role+'.capture.json')
            with (lowering_counters() if lowering_benchmark else nullcontext(None)) as launch_metrics:
                if role=='source':
                    argv=project.prepare_launch(old['descriptor'],old['build'],dev_port=0,start_paused=True,
                        checkpoint_dir=checkpoints,checkpoint_load='seed.pcec',reference_enabled=True,
                        code_capture=capture_path,capture_limit=128)['command']
                else:
                    argv=continuation.prepare_continuation_launch(output/'admission/receipt.json',
                        code_capture=capture_path,capture_limit=128)['command']
            require(current_epoch() is None,'Launch preparation capability escaped into the guest process')
            if launch_metrics is not None:
                require(launch_metrics['actual_emitter_calls']==(0 if role=='source' else 2),'Each new destination launch must freshly lower both producer graphs')
            launch_seconds=time.monotonic()-launch_started
            argv+=['--audio-out',str(runs/(role+'.wav'))]
            execution_started=time.monotonic()
            with session(argv,runs,role,environment) as client:
                before=client.call('status')
                client.advance(12,reference=role=='reference')
                status=client.call('status')
                ram=client.read_memory_block(0x1f0000,8192);_,rgb=client.capture('guest')
                saved=client.call('save_checkpoint',name=role+'.pcec')['checkpoint']
            capture,_=load_capture(capture_path)
            window=status['host']['checkpoint']['window']
            require(capture['complete'] is True and capture['dropped_instructions']==0
                    and capture['unreadable_instructions']==0,'Incomplete source capture')
            for key,hits in (('native_steps','native_hits'),('interpreter_steps','interpreted_hits')):
                require(sum(row[hits] for row in capture['observations'])==window[key],
                        'Source capture differs from newly retired '+key)
            final=json.loads((runs/(role+'.stdout')).read_text(encoding='utf-8'))
            require(type(final.get('guard_misses')) is int and final['guard_misses']==(1 if role=='source' else 0),
                    'Unexpected guard history before comparison projection')
            source_counts[role]=sorted((row['pc'],row['mpr'],row['physical'],row['data'],
                row['native_hits']+row['interpreted_hits']) for row in capture['observations'])
            rows[role]=dict(before=before,status=status,checkpoint=saved,
                final_report_sha256=project.sha256(runs/(role+'.stdout')),guard_misses=final['guard_misses'],
                launch_reaudit_seconds=launch_seconds,execution_seconds=time.monotonic()-execution_started,
                ram_sha256=hashlib.sha256(ram).hexdigest(),rgb_sha256=hashlib.sha256(rgb).hexdigest(),
                wav_sha256=project.sha256(runs/(role+'.wav')),marker=ram[2],
                source_retirements_sha256=hashlib.sha256(json.dumps(source_counts[role],separators=(',',':')).encode()).hexdigest())
            if launch_metrics is not None:rows[role]['launch_lowering_metrics']=launch_metrics
            require(ram[2]==0x77,'Guest did not execute its late marker write')
        # PCEDEVCP v1 has a 160-byte envelope and a 60-byte encoded HOST.
        # CORE fields are canonical, with four tier counters explicitly projected.
        def comparable(role):
            raw=(checkpoints/(role+'.pcec')).read_bytes();require(raw[:8]==b'PCEDEVCP','Unexpected checkpoint encoding')
            body=bytearray(raw[160:]);require(body[60:68]==b'PCECORE\0','Unexpected CORE encoding')
            for offset in (44,52,76,84):body[60+offset:60+offset+8]=bytes(8)
            if role=='source':body[120:128]=bytes(8)  # One expected old dispatch miss.
            return body
        for role in rows:
            for key in ('ram_sha256','rgb_sha256','wav_sha256','source_retirements_sha256'):
                require(rows[role][key]==rows['native'][key],role+' differs: '+key)
            require(comparable(role)==comparable('native'),'Complete encoded HOST/CORE differs: '+role)
        require(project.sha256(checkpoints/'native.pcec')==project.sha256(checkpoints/'repeat.pcec'),'Native repeat checkpoint differs')
        require(rows['source']['status']['host']['checkpoint']['window']['interpreter_steps']==1,'Expected exactly one old fallback')
        for role in ('native','repeat'):
            require(rows[role]['status']['host']['checkpoint']['window']['interpreter_steps']==0,'Unexpected new fallback')
        require(rows['reference']['status']['host']['checkpoint']['window']['native_steps']==0,'Reference retired native code')
        require(project.sha256(checkpoints/'seed.pcec')==admission['source_checkpoint']['sha256'],'Original checkpoint changed')
        report['tool_after']=project.source_identity(ROOT)
        require(report['tool_after']==report['tool'],'SDK changed during qualification')
        require(report['producer_sources']=={name:project.sha256(ROOT/name) for name in producers},
                'Workflow source changed during qualification')
        require(report['build_receipts']=={name:project.sha256(row['build']/'build-receipt.json')
                    for name,row in fixtures.items()},'Producer receipt changed during qualification')
        report.update(passed=True,rows=rows,elapsed_seconds=time.monotonic()-started,
            projections=['four execution-tier counters','source package expected guard miss: one'],
            imported_prefix_is_new_work=False)
    except Exception as error:
        report['error']=dict(type=type(error).__name__,message=str(error))
        raise
    finally:
        (output/'receipt.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--toolchain-root',required=True,type=Path)
    parser.add_argument('--source-producer',choices=('cache','recovery'),default='cache')
    parser.add_argument('--destination-producer',choices=('cache','recovery'),default='cache')
    parser.add_argument('--benchmark-lowering',action='store_true',help='Read-only controlled AB/BA lowering benchmark and operation-local emitter/recheck metrics')
    parser.add_argument('--history-inputs',type=int,default=0,help='Zero keeps declared fixture; 257..4095 selects authored model originals in history v3')
    args=parser.parse_args();result=qualify(args.out,args.toolchain_root,
        source_producer=args.source_producer,destination_producer=args.destination_producer,lowering_benchmark=args.benchmark_lowering,history_inputs=args.history_inputs)
    print(json.dumps(dict(passed=result['passed'],elapsed_seconds=result['elapsed_seconds']),indent=2))
