"""Checkpoint-seeded input sweeps with persistent hosts and executed-code novelty.

This is bounded discovery, not a TAS synchronization or whole-game certificate.
Only ordinary inputs advance the guest. Caller callbacks remain a trust boundary.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from pcerecomp import project, replay_inputs as inputs
from pcerecomp.capture import load_capture
from scripts import dev_explore as ex
from scripts.dev_client import DevClient, _capture_view
from scripts.dev_route import _quiescence_projection

FORMAT = 'pce-checkpoint-replay-2'
STATE_MAX_BYTES = 512*1024*1024
MAX_FRAMES = 10_000_000
MAX_SEEDS = 256
MAX_TRIALS = 4096
MAX_ATTEMPTS = 3
MAX_CHUNKS = 65536
HELPERS = ('scripts/dev_replay.py', 'scripts/dev_explore.py', 'scripts/dev_client.py',
           'scripts/dev_route.py', 'scripts/dev_journal.py', 'pcerecomp/replay_inputs.py')
require = ex._require
integer = ex._integer
pin = ex._pin
check = ex._check
write = ex._write
read = ex._json


def _helpers(): return {name: project.sha256(ROOT/name) for name in HELPERS}


def _recording_binding(recording,binding):
    files=binding.get('package',{}).get('files',{})
    require(type(files) is dict and any(files.get(name)==recording['source']['sha256']
            for name in ('cartridge','disc','payload')),
            'Recording source differs from the bound cartridge/disc/payload')


def package_binding(descriptor, build):
    return ex.package_binding(descriptor, build)


def _number(value, low, high, name):
    require(type(value) in (int,float) and math.isfinite(value) and low <= value <= high,
            name+' outside finite bounds')
    return value


def _limits(value):
    fields = {'chunk_frames','min_frames','stagnation_frames','max_frames',
              'min_wall_seconds','max_wall_seconds','max_identities','hold_frames'}
    require(type(value) is dict and set(value)==fields, 'Invalid replay limits')
    integer(value['chunk_frames'],1,600,'chunk_frames')
    integer(value['max_frames'],1,MAX_FRAMES,'max_frames')
    integer(value['min_frames'],1,value['max_frames'],'min_frames')
    integer(value['stagnation_frames'],1,MAX_FRAMES,'stagnation_frames')
    integer(value['max_identities'],1,1048576,'max_identities')
    integer(value['hold_frames'],1,600,'hold_frames')
    _number(value['max_wall_seconds'],.1,86400,'max_wall_seconds')
    _number(value['min_wall_seconds'],0,value['max_wall_seconds'],'min_wall_seconds')
    return value


def _config(value):
    fields={'format','schema','binding','controller','seed','recording','original_recording',
            'baseline_start_frame','baseline_frames','seed_interval_frames','trials_per_cohort',
            'random_seed','limits'}
    require(type(value) is dict and fields<=set(value)<=fields|{'movie_stagnation_frames'} and value['format']==FORMAT
            and type(value['schema']) is int and value['schema']==2,'Invalid replay configuration')
    ex._binding(value['binding'])
    require(value['controller']==_helpers(),'Replay controller changed')
    check(value['seed']);check(value['original_recording'])
    recording=inputs.load_recording(value['recording']['path'])
    _recording_binding(recording,value['binding'])
    check(value['recording'])
    require(ex._encoded(recording)==check(value['recording']),'Recording is not canonical')
    start=integer(value['baseline_start_frame'],0,recording['frame_count']-1,'baseline_start_frame')
    length=integer(value['baseline_frames'],1,recording['frame_count']-start,'baseline_frames')
    interval=integer(value['seed_interval_frames'],1,MAX_FRAMES,'seed_interval_frames')
    seeds=1+math.ceil(length/interval)
    require(seeds<=MAX_SEEDS,'Seed-bank capacity exceeded')
    trials=integer(value['trials_per_cohort'],1,32,'trials_per_cohort')
    require(seeds*trials*len(inputs.COHORTS)<=MAX_TRIALS,'Trial capacity exceeded')
    integer(value['random_seed'],0,(1<<64)-1,'random_seed')
    if 'movie_stagnation_frames' in value:
        integer(value['movie_stagnation_frames'],1,MAX_FRAMES,'movie_stagnation_frames')
    _limits(value['limits'])
    require(math.ceil(length/value['limits']['chunk_frames'])+seeds<=MAX_CHUNKS
            and math.ceil(value['limits']['max_frames']/value['limits']['chunk_frames'])<=MAX_CHUNKS,
            'Replay chunk count exceeds supported bound')
    require(start+length+value['limits']['max_frames']<=MAX_FRAMES,'Input timeline exceeds frame bound')
    return recording


def initialize(directory, *, binding, seed_checkpoint, recording_path,
               baseline_start_frame=0, baseline_frames=None, seed_interval_frames=300,
               trials_per_cohort=4, random_seed=1, chunk_frames=300, min_frames=18000,
               stagnation_frames=1800, max_frames=36000, min_wall_seconds=0,
               max_wall_seconds=600, max_identities=65536, hold_frames=30, movie_stagnation_frames=36000):
    """Create an immutable replay experiment. Frames and wall seconds are distinct.

    The initial supplied checkpoint joins the bank alongside periodic/end cuts.
    Recording alignment is caller-declared; no foreign emulator state is imported.
    """
    directory=ex._ordinary(directory)
    require(not directory.exists(),'Replay directory already exists')
    original=pin(recording_path);recording=inputs.load_recording(recording_path)
    if baseline_frames is None: baseline_frames=recording['frame_count']-baseline_start_frame
    limits=dict(chunk_frames=chunk_frames,min_frames=min_frames,stagnation_frames=stagnation_frames,
                max_frames=max_frames,min_wall_seconds=min_wall_seconds,max_wall_seconds=max_wall_seconds,
                max_identities=max_identities,hold_frames=hold_frames)
    _limits(limits)
    integer(baseline_start_frame,0,recording['frame_count']-1,'baseline_start_frame')
    integer(baseline_frames,1,recording['frame_count']-baseline_start_frame,'baseline_frames')
    integer(seed_interval_frames,1,MAX_FRAMES,'seed_interval_frames')
    integer(trials_per_cohort,1,32,'trials_per_cohort');integer(random_seed,0,(1<<64)-1,'random_seed')
    integer(movie_stagnation_frames,1,MAX_FRAMES,'movie_stagnation_frames')
    require(1+math.ceil(baseline_frames/seed_interval_frames)<=MAX_SEEDS,'Seed-bank capacity exceeded')
    require((1+math.ceil(baseline_frames/seed_interval_frames))*trials_per_cohort*len(inputs.COHORTS)
            <=MAX_TRIALS,'Trial capacity exceeded')
    require(math.ceil(baseline_frames/chunk_frames)+1+math.ceil(baseline_frames/seed_interval_frames)<=MAX_CHUNKS
            and math.ceil(max_frames/chunk_frames)<=MAX_CHUNKS,'Replay chunk count exceeds supported bound')
    ex._binding(binding)
    _recording_binding(recording,binding)
    require(baseline_start_frame+baseline_frames+max_frames<=MAX_FRAMES,'Input timeline exceeds frame bound')
    seed=pin(seed_checkpoint)
    directory.mkdir();(directory/'cases').mkdir();(directory/'claims').mkdir()
    copied=write(directory/'recording.json',recording)
    config=dict(format=FORMAT,schema=2,binding=copy.deepcopy(binding),controller=_helpers(),seed=seed,
        recording=copied,original_recording=original,baseline_start_frame=baseline_start_frame,
        baseline_frames=baseline_frames,seed_interval_frames=seed_interval_frames,
        trials_per_cohort=trials_per_cohort,random_seed=random_seed,limits=limits,
        movie_stagnation_frames=movie_stagnation_frames)
    _config(config);write(directory/'config.json',config)
    state=_initial(config);_save(directory,state)
    return state


def _initial(config):
    return dict(format=FORMAT,schema=2,status='pending',accepted_trials=0,attempts=0,
        charged_frame_allowance=0,accepted_frames=0,coverage=[],seeds=[],results=[],
        config_sha256=ex._sha(ex._encoded(config)),imported_work_is_fresh=False)


def _save(directory,state):
    temporary=directory/'state.next.json'
    require(not temporary.exists(),'Interrupted replay state publication requires investigation')
    _write_state(temporary,state);os.replace(temporary,directory/'state.json')


def _key(row): return row['pc'],tuple(row['mpr']),tuple(row['data'])
def _key_json(keys): return [[pc,list(mpr),list(data)] for pc,mpr,data in sorted(keys)]
def _key_set(rows): return {(pc,tuple(mpr),tuple(data)) for pc,mpr,data in rows}


def stop_reason(frames, elapsed, last_novel_frame, limits):
    """Hard caps take precedence; never relabel an unmet minimum as stagnation."""
    _limits(limits)
    integer(frames,0,limits['max_frames'],'executed frames')
    _number(elapsed,0,86400+600,'elapsed wall seconds')
    integer(last_novel_frame,0,frames,'last novelty frame')
    if frames>=limits['max_frames']: return 'max_frames'
    if elapsed>=limits['max_wall_seconds']: return 'max_wall_seconds'
    if (frames>=limits['min_frames'] and elapsed>=limits['min_wall_seconds']
            and frames-last_novel_frame>=limits['stagnation_frames']): return 'stagnation'
    return None


def _row(row,index):
    require(type(row) is dict and set(row)=={'source_id','pc','mpr','physical','data','native_hits','interpreted_hits'},
            'Invalid stored-identity row')
    require(type(row['source_id']) is int and row['source_id']==index,'Stored identity index changed')
    integer(row['pc'],0,65535,'source PC')
    require(type(row['mpr']) is list and len(row['mpr'])==8,'Source requires every MPR')
    for b in row['mpr']: integer(b,0,255,'source MPR')
    require(type(row['data']) is list and 1<=len(row['data'])<=7,'Source byte length invalid')
    for b in row['data']: integer(b,0,255,'stored source byte')
    require(row['physical']==[(row['mpr'][((row['pc']+i)&65535)>>13]<<13)
                             |((row['pc']+i)&8191) for i in range(len(row['data']))],
            'Stored source physical mapping changed')
    for name in ('native_hits','interpreted_hits'):integer(row[name],0,(1<<64)-1,name)
    require(row['native_hits']+row['interpreted_hits']>0,'Stored source has no actual work')
    return row


def _strict_pairs(items):
    out={}
    for key,value in items:
        require(key not in out,'Duplicate replay JSON field');out[key]=value
    return out


def _decode(raw):
    return json.loads(raw,object_pairs_hook=_strict_pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite replay JSON')))


def _read_state(path):
    value=_decode(ex._read(path,STATE_MAX_BYTES))
    require(type(value) is dict and value.get('format')==FORMAT
            and type(value.get('schema')) is int and value['schema']==2,
            'Unsupported replay state schema; no historical conversion')
    return value


def _write_state(path,value):
    path=ex._ordinary(path);total=0;digest=hashlib.sha256()
    encoder=json.JSONEncoder(sort_keys=True,separators=(',',':'),allow_nan=False,ensure_ascii=True)
    with path.open('xb') as stream:
        for fragment in encoder.iterencode(value):
            raw=fragment.encode('ascii');total+=len(raw)
            require(total+1<=STATE_MAX_BYTES,'Replay state byte bound exceeded')
            stream.write(raw);digest.update(raw)
        stream.write(b'\n');digest.update(b'\n');stream.flush();os.fsync(stream.fileno())
    # Reread in bounded blocks, preserving raw byte/hash and single-link gates.
    _stream_hash(dict(path=str(path),size_bytes=total+1,sha256=digest.hexdigest()))


def _stream_hash(bound):
    require(type(bound) is dict and set(bound)=={'path','sha256','size_bytes'},'Invalid streaming artifact binding')
    require(type(bound['size_bytes']) is int and 0<=bound['size_bytes']<=ex.MAX_ARTIFACT_BYTES
            and type(bound['sha256']) is str and re.fullmatch('[0-9a-f]{64}',bound['sha256']) is not None,
            'Invalid streaming artifact size or SHA256')
    path=ex._ordinary(bound['path']);before=path.stat()
    require(path.is_file() and before.st_nlink==1 and before.st_size==bound['size_bytes']
            and before.st_size<=ex.MAX_ARTIFACT_BYTES,'Invalid streaming artifact extent')
    digest=hashlib.sha256();total=0
    with path.open('rb') as stream:
        while raw:=stream.read(min(1024*1024,bound['size_bytes']-total+1)):
            total+=len(raw)
            require(total<=bound['size_bytes'],'Streaming artifact grew beyond pinned extent')
            digest.update(raw)
    after=path.stat()
    require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==
            (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
            and total==before.st_size and digest.hexdigest()==bound['sha256'],
            'Streaming artifact changed')


def _stream_chunks(bound):
    _stream_hash(bound)
    path=ex._ordinary(bound['path']);before=path.stat();digest=hashlib.sha256();total=0;count=0
    with path.open('rb') as stream:
        while raw:=stream.readline(min(ex.MAX_JSON_BYTES+1,bound['size_bytes']-total+1)):
            total+=len(raw)
            require(total<=bound['size_bytes'],'Original replay trace grew beyond pinned extent')
            digest.update(raw);count+=1
            require(len(raw)<=ex.MAX_JSON_BYTES and raw.endswith(b'\n') and count<=MAX_CHUNKS,
                    'Replay trace line/count bound exceeded')
            value=_decode(raw)
            require(ex._encoded(value)==raw,'Noncanonical original replay trace row')
            yield value
    after=path.stat()
    require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==
            (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
            and total==bound['size_bytes'] and digest.hexdigest()==bound['sha256'],
            'Original replay trace changed while validating')


def _novelty(chunks,known,final_capture,request,recording):
    limits=request['limits'];baseline=request['kind']=='baseline'
    seen=set();last=0;frames=0;previous_wall=0;previous_retired=0;count=0;summary=None;gaps=[]
    final={_key(row):row for row in final_capture['observations']}
    timeline=inputs.InputTimeline(recording);offset=request['recording_start']
    for index,chunk in enumerate(chunks):
        if index and not baseline:
            require(stop_reason(frames,previous_wall,last,limits) is None,
                    'Replay continued beyond its declared stopping condition')
        require(type(chunk) is dict and set(chunk)=={'index','frames','elapsed_seconds','runs','summary','sources','new_keys'},
                'Invalid replay chunk')
        require(type(chunk['index']) is int and chunk['index']==index,'Replay chunk sequence differs')
        extent=integer(chunk['frames'],1,limits['chunk_frames'],'chunk frames');frames+=extent
        expected=(timeline.slice_runs(offset,extent) if baseline else
            timeline.generate_runs(cohort=request['cohort'],seed=request['seed'],start_frame=offset,
                                   frames=extent,hold_frames=limits['hold_frames']))
        require(chunk['runs']==expected,'Replay input trace differs from deterministic generator');offset+=extent
        wall=_number(chunk['elapsed_seconds'],previous_wall,86400+600,'chunk wall seconds');previous_wall=wall
        summary=chunk['summary'];_capture_view(summary)
        require(summary['enabled'] and summary['complete'] and summary['runtime_abi']==29,'Lossy or disabled replay capture')
        require(summary['retired_instructions']>=previous_retired,'Capture clock moved backwards')
        previous_retired=summary['retired_instructions']
        require(type(chunk['sources']) is list,'Invalid appended source rows')
        fresh=set()
        for row in chunk['sources']:
            _row(row,len(seen));key=_key(row)
            require(key not in seen,'Duplicate appended source identity');seen.add(key)
            full=final.get(key)
            require(full is not None and row['physical']==full['physical']
                    and row['native_hits']<=full['native_hits'] and row['interpreted_hits']<=full['interpreted_hits'],
                    'Stored capture witness differs from final capture')
            if key not in known:fresh.add(key)
        require(len(seen)==summary['identity_count'],'Stored identity append extent differs')
        require(type(chunk['new_keys']) is int and chunk['new_keys']==len(fresh),'Novelty accounting differs from actual bytes')
        if fresh:
            if frames-extent-last>0:gaps.append([last,frames-extent])
            last=frames
        known.update(fresh);require(len(known)<=limits['max_identities'],'Executed identity union exceeds bound')
        count+=1
    require(count,'Replay executed no chunks')
    require(set(final)==seen,'Stored identity append pages differ from final encoded capture')
    require(summary['retired_instructions']==final_capture['retired_instructions'],
            'Final capture differs from final paused novelty epoch')
    for name,hits in [('native_instructions','native_hits'),('interpreted_instructions','interpreted_hits')]:
        require(summary[name]==sum(row[hits] for row in final_capture['observations']),
                'Final capture tier differs from final paused novelty epoch')
    if frames>last:gaps.append([last,frames])
    return frames,previous_wall,last,known,count,gaps


def movie_stagnation(gaps, threshold):
    """deepeel-style desync signal for a movie replay: long stretches with no new code.

    A movie is never cut short for this; it is a diagnostic. A stretch counts
    when no new executed identity appeared for at least ``threshold`` frames.
    """
    if threshold is None:
        return None
    long=[[start,end] for start,end in gaps if end-start>=threshold]
    return dict(threshold_frames=threshold,longest_frames=max((end-start for start,end in gaps),default=0),
                stretches=long,probably_desynced=bool(long),
                meaning='No new executed code for at least threshold frames: the movie is probably '
                        'desynced or the game is idling. Coverage up to and after it is kept.')


def _saved(entry,before,case):
    require(type(entry) is dict and set(entry)=={'path','metadata','input_frame'},'Invalid bank checkpoint')
    p=ex._ordinary(entry['path']);require(p.is_relative_to(case),'Saved checkpoint escaped attempt')
    bound=pin(p);metadata=entry['metadata']
    require(metadata['sha256']==bound['sha256'],'Saved checkpoint hash differs')
    for name in ('frame','ticks'):require(metadata[name]==before[name],'Saved checkpoint clock differs')
    for name in ('native_steps','interpreter_steps'):
        require(metadata[name]==before['host'][name],'Saved checkpoint counters differ')
    return dict(checkpoint=bound,input_frame=entry['input_frame'],metadata=metadata)


def _validate_result(raw,case,parent,recording,request,known):
    fields={'before','status','capture','final_report','checkpoint','saved','chunk_trace','chunk_count','stop_reason','elapsed_seconds','evidence','natural_quit'}
    require(type(raw) is dict and set(raw)==fields,'Invalid replay execution result')
    require(raw['natural_quit'] is True,'Replay host did not naturally quit')
    integer(raw['chunk_count'],1,MAX_CHUNKS,'chunk count')
    artifacts={}
    for name in ('capture','final_report','checkpoint'):
        path=ex._ordinary(raw[name]);require(path.is_relative_to(case),'Replay output escaped attempt')
        artifacts[name]=pin(path)
    evidence={}
    require(type(raw['evidence']) is dict and 1<=len(raw['evidence'])<=32,'Invalid replay evidence list')
    for name,path in raw['evidence'].items():
        require(type(name) is str and re.fullmatch('[a-z][a-z0-9_-]{0,63}',name),'Invalid replay evidence name')
        path=ex._ordinary(path);require(path.is_relative_to(case),'Replay evidence escaped attempt');evidence[name]=pin(path)
    require('chunks' in evidence,'Replay lacks original chunk trace')
    require(raw['chunk_trace']==evidence['chunks'],'Replay trace pin differs from bound original')
    capture,_=load_capture(Path(artifacts['capture']['path']))
    require(capture['runtime_abi']==29 and capture['complete'] and capture['dropped_instructions']==0
            and capture['unreadable_instructions']==0,'Incomplete replay capture')
    before,after=raw['before'],raw['status'];origin=before['host']['checkpoint']
    require(before.get('paused') is True and after.get('paused') is True,'Replay did not settle paused')
    require(origin['resumed'] is True and origin['origin']['sha256']==parent['sha256'],'Wrong replay checkpoint origin')
    for name in ('frame','ticks'):
        require(before[name]==origin['origin'][name],'Imported checkpoint clock differs')
    for name in ('native_steps','interpreter_steps'):
        require(before['host'][name]==origin['origin'][name],'Imported checkpoint counters differ')
    require(origin['window']==dict(ticks=0,native_steps=0,interpreter_steps=0),'Imported work reported as fresh')
    require(after['host']['checkpoint']['origin']==origin['origin'] and capture.get('checkpoint_origin')==origin['origin'],
            'Replay capture origin differs')
    window=after['host']['checkpoint']['window']
    for name,hits in [('native_steps','native_hits'),('interpreter_steps','interpreted_hits')]:
        require(after['host'][name]-before['host'][name]==window[name]
                and sum(row[hits] for row in capture['observations'])==window[name],'Replay fresh work differs')
    require(after['ticks']-before['ticks']==window['ticks'],'Replay tick window differs')
    frames,last_chunk_wall,last,union,chunk_count,gaps=_novelty(
        _stream_chunks(raw['chunk_trace']),set(known),capture,request,recording)
    require(chunk_count==raw['chunk_count'],'Replay chunk count differs from original trace')
    wall=_number(raw['elapsed_seconds'],last_chunk_wall,86400+600,'stop decision wall seconds')
    require(after['frame']-before['frame']==frames,'Replay time extent differs')
    require(frames<=request['frames'],'Replay exceeded requested frame allowance')
    reason=('recording_end' if frames==request['frames'] else 'max_wall_seconds') if request['kind']=='baseline' else stop_reason(frames,wall,last,request['limits'])
    require(raw['stop_reason']==reason and reason is not None,'Replay stopping reason is unjustified')
    if request['kind']=='baseline':require(reason=='recording_end','Baseline replay did not complete recording')
    saved=[]
    for row in raw['saved']:
        require(type(row) is dict and set(row)=={'checkpoint','status'},'Invalid saved bank record')
        saved.append(_saved(row['checkpoint'],row['status'],case))
    require(saved and saved[-1]['checkpoint']==artifacts['checkpoint'],'Final replay checkpoint absent')
    require(saved[-1]['metadata']['frame']==after['frame'] and saved[-1]['metadata']['ticks']==after['ticks']
            and all(saved[-1]['metadata'][name]==after['host'][name] for name in ('native_steps','interpreter_steps')),
            'Final checkpoint differs from paused replay')
    expected_offsets=([request['recording_start']+n for n in range(request['seed_interval_frames'],request['frames'],request['seed_interval_frames'])]
                      +[request['recording_start']+request['frames']] if request['kind']=='baseline' else [request['recording_start']+frames])
    require([row['input_frame'] for row in saved]==expected_offsets,'Seed/checkpoint input offsets differ')
    for row in saved:
        require(row['metadata']['frame']-before['frame']==row['input_frame']-request['recording_start'],
                'Seed recording offset differs from actual frame advance')
    final=read(artifacts['final_report']['path']);require(final.get('stop')=='dev_quit','Replay guest fault or forced termination')
    integer(final.get('guard_misses'),0,(1<<64)-1,'guard misses')
    for name in ('native_steps','interpreter_steps'):require(final[name]==after['host'][name],'Replay final counters differ')
    check(parent)
    return dict(artifacts=artifacts,evidence=evidence,before=before,status=after,chunk_count=chunk_count,saved=saved,
        fresh_work=window,imported_origin=origin['origin'],imported_audio=origin.get('audio_origin'),
        stop_reason=reason,elapsed_seconds=wall,last_novel_frame=last,simulated_frames=frames,
        minimum_frames_met=frames>=request['limits']['min_frames'],
        minimum_wall_met=wall>=request['limits']['min_wall_seconds'],source_identity_count=len(capture['observations']),
        new_source_keys=len(union-set(known)),guard_misses=final['guard_misses'],imported_work_is_fresh=False,
        # Only experiments created with a movie-stagnation threshold carry this
        # field, so earlier experiments still resume byte-for-byte.
        **({'movie_stagnation':movie_stagnation(gaps,request['movie_stagnation_frames'])}
           if request['kind']=='baseline' and request.get('movie_stagnation_frames') is not None else {})),union


def _request(config,state,job):
    if job==0:
        extra={'movie_stagnation_frames':config['movie_stagnation_frames']} if 'movie_stagnation_frames' in config else {}
        return config['seed'],dict(kind='baseline',recording_start=config['baseline_start_frame'],
            frames=config['baseline_frames'],seed_interval_frames=config['seed_interval_frames'],limits=config['limits'],**extra)
    index=job-1;per_seed=config['trials_per_cohort']*len(inputs.COHORTS)
    seed=state['seeds'][index//per_seed];cohort=inputs.COHORTS[(index%per_seed)//config['trials_per_cohort']]
    return seed['checkpoint'],dict(kind='trial',recording_start=seed['input_frame'],frames=config['limits']['max_frames'],
        cohort=cohort,seed=(config['random_seed']+index)&((1<<64)-1),limits=config['limits'])


def _accept(state,result,config,job,union):
    state['coverage']=_key_json(union)
    state['accepted_frames']+=result['status']['frame']-result['before']['frame']
    if job==0:
        state['seeds']=[dict(checkpoint=config['seed'],input_frame=config['baseline_start_frame'])]
        state['seeds'] += [dict(checkpoint=row['checkpoint'],input_frame=row['input_frame']) for row in result['saved']]
    else:state['accepted_trials']+=1
    state['results'].append(result)


def _partial(case):
    values=[]
    if case.exists():
        for p in sorted(case.rglob('*')):
            ex._ordinary(p)
            if p.is_file():
                require(len(values)<ex.MAX_PARTIAL_FILES,'Too many partial replay files')
                values.append(pin(p))
    return values


def _failed(value,case):
    require(type(value) is dict and set(value)=={'schema','passed','interrupted','execution_qualified','reason','artifacts'}
            and value['schema']==1 and value['passed'] is False and value['execution_qualified'] is False
            and type(value['interrupted']) is bool and type(value['reason']) is str,'Invalid failed replay receipt')
    require(type(value['artifacts']) is list,'Invalid failed replay artifact list')
    for item in value['artifacts']:check(item)
    current=[p for p in _partial(case) if Path(p['path'])!=case/'receipt.json']
    require(value['artifacts']==current,'Failed replay artifact membership or bytes changed')


def _case_membership(directory,expected_cases):
    for p in (directory/'cases').iterdir():
        ex._ordinary(p);require(p.is_dir() and str(p) in expected_cases,'Unclaimed replay output')


def _restore(directory,config,recording,recover):
    state=_initial(config);job=0;retries=0;expected_cases=set();claim_names=sorted((directory/'claims').iterdir())
    require(len(claim_names)<=1+MAX_TRIALS*MAX_ATTEMPTS,'Replay claim count exceeds bound')
    for sequence,path in enumerate(claim_names):
        require(path.name=='claim-%08d.json'%sequence,'Replay claims are not contiguous')
        claim=read(path);parent,request=_request(config,state,job)
        require(claim==dict(schema=1,sequence=sequence,job=job,attempt=retries,parent=parent,request=request,
                           known_sha256=ex._sha(ex._encoded(state['coverage']))),'Replay claim differs from reconstructed history')
        case=directory/'cases'/('attempt-%08d'%sequence);expected_cases.add(str(case))
        state['attempts']+=1;state['charged_frame_allowance']+=request['frames']
        receipt=case/'receipt.json'
        if not receipt.exists():
            require(sequence==len(claim_names)-1,'Unretired replay claim precedes another')
            require(recover,'Interrupted replay requires explicit recovery after retiring its owned host')
            case.mkdir(exist_ok=True)
            write(receipt,dict(schema=1,passed=False,interrupted=True,execution_qualified=False,
                reason='Caller asserts former owned host retired; no completion inferred',artifacts=_partial(case)))
        value=read(receipt)
        require(type(value.get('passed')) is bool,'Replay receipt lacks explicit status')
        if value['passed']:
            require(type(value.get('files')) is list,'Accepted replay has no complete file closure')
            for item in value['files']:check(item)
            require(value['files']==[p for p in _partial(case) if Path(p['path'])!=case/'receipt.json'],
                    'Accepted replay artifact membership changed')
            check(value['runner_result'])
            actual=read(case/'result.json')
            checked,union=_validate_result(actual,case,parent,recording,request,_key_set(state['coverage']))
            require(value==dict(schema=1,passed=True,execution_qualified=False,result=checked,
                                runner_result=pin(case/'result.json'),files=value['files']),'Retained replay result changed')
            _accept(state,checked,config,job,union);job+=1;retries=0
        else:
            _failed(value,case)
            if not value.get('interrupted'):
                require(sequence==len(claim_names)-1,'Failed replay precedes another claim')
                _case_membership(directory,expected_cases)
                state['status']='failed';return state,job,retries
            retries+=1;require(retries<MAX_ATTEMPTS,'Interrupted replay retry limit reached')
    _case_membership(directory,expected_cases)
    total=1+(len(state['seeds'])*config['trials_per_cohort']*len(inputs.COHORTS) if state['seeds'] else 0)
    state['status']='complete' if state['seeds'] and job==total else 'pending'
    return state,job,retries


def _projection_archives(directory,config):
    expected=ex._sha(ex._encoded(config));files=list(directory.glob('interrupted-projection-*'))
    require(len(files)<=MAX_TRIALS*MAX_ATTEMPTS*2,'Interrupted projection archive count exceeded')
    receipts={p for p in files if re.fullmatch(r'interrupted-projection-[0-9]{8}\.receipt\.json',p.name)}
    raw={p for p in files if re.fullmatch(r'interrupted-projection-[0-9]{8}\.json',p.name)}
    require(len(files)==len(receipts)+len(raw),'Unexpected projection archive member')
    for path in receipts:
        value=read(path)
        require(type(value) is dict and set(value)=={'schema','kind','config_sha256','original','retained','reason'}
                and type(value['schema']) is int and value['schema']==1
                and value['kind']=='pce-interrupted-projection-1' and value['config_sha256']==expected
                and type(value['reason']) is str,'Invalid projection archive receipt')
        retained=path.with_name(path.name.replace('.receipt.json','.json'))
        require(retained in raw and value['retained']['path']==str(retained),'Projection archive membership differs')
        original=value['original'];require(type(original) is dict and set(original)=={'path','sha256','size_bytes'}
            and original['path'] in (str(directory/'state.next.json'),str(directory/'state.json'))
            and all(original[name]==value['retained'][name] for name in ('sha256','size_bytes')),
            'Projection archive original binding differs')
        _stream_hash(value['retained'])
    require(len(raw)==len(receipts),'Unreceipted projection archive requires investigation')


def _archive_projection(directory,path,config,reason):
    # The projection is never parsed for authority. Explicit recovery asserts the
    # former owned host retired; original claims/captures remain the sole proof.
    bound=pin(path)
    count=len(list(directory.glob('interrupted-projection-*.receipt.json')))
    require(count<MAX_TRIALS*MAX_ATTEMPTS,'Interrupted projection archive count exceeded')
    retained=directory/('interrupted-projection-%08d.json'%count)
    receipt=directory/('interrupted-projection-%08d.receipt.json'%count)
    require(not retained.exists() and not receipt.exists(),'Projection archive target exists')
    target=dict(bound,path=str(retained))
    os.rename(path,retained);_stream_hash(target)
    write(receipt,dict(schema=1,kind='pce-interrupted-projection-1',config_sha256=ex._sha(ex._encoded(config)),
                       original=bound,retained=target,reason=reason))


def run(directory,runner,*,max_trials=None,recover_interrupted=False):
    """Execute pending jobs. Each trial uses one persistent, independently owned host."""
    directory=ex._ordinary(directory)
    require(type(recover_interrupted) is bool,'Recovery flag must be boolean')
    if max_trials is not None:integer(max_trials,0,MAX_TRIALS,'max_trials')
    with ex._lock(directory):
        config=read(directory/'config.json');recording=_config(config)
        _projection_archives(directory,config)
        unfinished=directory/'state.next.json'
        if unfinished.exists():
            require(recover_interrupted,'Interrupted state publication requires explicit recovery')
            _archive_projection(directory,unfinished,config,'Interrupted unpublished projection; no completion inferred')
        current=directory/'state.json'
        if current.exists():
            try:previous=_read_state(current)
            except (ValueError,UnicodeError):
                require(recover_interrupted,'Invalid state projection requires explicit recovery')
                _archive_projection(directory,current,config,'Invalid projection; authoritative raw claims must be reconstructed')
                previous=None
        else:
            require(recover_interrupted,'Missing state projection requires explicit recovery')
            previous=None
        state,job,retries=_restore(directory,config,recording,recover_interrupted)
        if previous is None:previous=dict(config_sha256=state['config_sha256'])
        # The durable claim/receipt log is authoritative. A crash may interrupt
        # publication of this disposable projection, so refresh it after replay.
        require(previous.get('config_sha256')==state['config_sha256'],'Replay state selects another configuration')
        _save(directory,state)
        if state['status'] in ('failed','complete'):return copy.deepcopy(state)
        completed=0
        while job==0 or max_trials is None or completed<max_trials:
            parent,request=_request(config,state,job);sequence=state['attempts']
            claim=dict(schema=1,sequence=sequence,job=job,attempt=retries,parent=parent,request=request,
                       known_sha256=ex._sha(ex._encoded(state['coverage'])))
            write(directory/'claims'/('claim-%08d.json'%sequence),claim)
            case=directory/'cases'/('attempt-%08d'%sequence);case.mkdir()
            state['attempts']+=1;state['charged_frame_allowance']+=request['frames'];state['status']='running';_save(directory,state)
            try:
                raw=runner(Path(parent['path']),copy.deepcopy(recording),copy.deepcopy(request),_key_set(state['coverage']),case)
                raw_pin=write(case/'result.json',raw)
                result,union=_validate_result(raw,case,parent,recording,request,_key_set(state['coverage']))
                _config(config)
                write(case/'receipt.json',dict(schema=1,passed=True,execution_qualified=False,result=result,
                    runner_result=raw_pin,files=_partial(case)))
                _accept(state,result,config,job,union)
            except Exception as error:
                artifacts=[p for p in _partial(case) if Path(p['path'])!=case/'receipt.json']
                write(case/'receipt.json',dict(schema=1,passed=False,interrupted=False,execution_qualified=False,
                    reason=type(error).__name__+': '+str(error)+_host_detail(case),artifacts=artifacts))
                state['status']='failed';_save(directory,state);return copy.deepcopy(state)
            job+=1;retries=0
            if job>1:completed+=1
            state['status']='complete' if job==1+len(state['seeds'])*config['trials_per_cohort']*len(inputs.COHORTS) else 'pending'
            _save(directory,state)
            if state['status']=='complete':break
        return copy.deepcopy(state)


class ReplayTCPRunner:
    """One persistent headless host per baseline/trial; no GPU or live-owner process."""
    def __init__(self,descriptor,build,*,reference=False,capture_limit=65536):
        self.descriptor,self.build=Path(descriptor),Path(build)
        require(type(reference) is bool,'reference must be boolean');self.reference=reference
        self.capture_limit=integer(capture_limit,1,1048576,'capture_limit')

    def __call__(self,parent_checkpoint,recording,request,known_keys,case):
        case=ex._ordinary(case);checkpoints=case/'checkpoints';checkpoints.mkdir()
        parent=pin(parent_checkpoint);raw=check(parent)
        with (checkpoints/'parent.pcec').open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        checked=project.verify(self.descriptor);timeline=inputs.InputTimeline(recording)
        source=next((checked['files'][name] for name in ('cartridge','disc','payload') if name in checked['files']),None)
        require(source is not None,'Replay package has no bound recording source')
        inputs.validate_recording(recording,source_path=source)
        require(checked['config']['limits']['wall_seconds']>=request['limits']['max_wall_seconds'],
                'Consumer wall deadline is shorter than requested replay deadline')
        capture=case/'capture.jsonl'
        launch=project.prepare_launch(self.descriptor,self.build,dev_port=0,start_paused=True,
            checkpoint_dir=checkpoints,checkpoint_load='parent.pcec',reference_enabled=True,
            code_capture=capture,capture_limit=self.capture_limit,capture_profile='extended')
        require(read(self.build/'build-receipt.json').get('desktop') is False,'Replay requires a headless package')
        write(case/'launch.json',launch)
        stdout_path,stderr_path=case/'final.json',case/'stderr.log'
        with stdout_path.open('xb') as stdout,stderr_path.open('xb') as stderr,(case/'chunks.jsonl').open('xb') as trace:
            from pcerecomp.host_session import owned_process
            with owned_process(launch['command'],stdout,stderr,stderr_path,label='replay-host',evidence=case) as (process,port):
                with DevClient(port,timeout=30,journal=case/'wire.jsonl') as client:
                    for port in range(5):client.call('set_input',port=port,mask=0)
                    before=client.call('status');chunk_count=0;saved=[];source_count=0;known=set(known_keys)
                    elapsed=0;last=0;started=time.monotonic();limits=request['limits'];reason=None
                    def bounded(method,*args,**kwargs):
                        remaining=limits['max_wall_seconds']-(time.monotonic()-started)
                        require(remaining>0,'Replay deadline interrupted an incomplete chunk; no accepted work inferred')
                        client.timeout=min(30,remaining)
                        result=method(*args,**kwargs)
                        require(time.monotonic()-started<limits['max_wall_seconds'],
                                'Replay deadline expired during an incomplete chunk; no accepted work inferred')
                        return result
                    while True:
                        wall=time.monotonic()-started
                        if request['kind']=='trial':reason=stop_reason(elapsed,wall,last,limits)
                        elif elapsed==request['frames']:reason='recording_end'
                        elif wall>=limits['max_wall_seconds']:reason='max_wall_seconds'
                        if reason is not None:break
                        count=min(limits['chunk_frames'],request['frames']-elapsed)
                        if request['kind']=='baseline':
                            count=min(count,request['seed_interval_frames']-(elapsed%request['seed_interval_frames']))
                        offset=request['recording_start']+elapsed
                        runs=(timeline.slice_runs(offset,count) if request['kind']=='baseline' else
                            timeline.generate_runs(cohort=request['cohort'],seed=request['seed'],
                                start_frame=offset,frames=count,hold_frames=limits['hold_frames']))
                        for pulse in runs:
                            for port in range(5):bounded(client.call,'set_input',port=port,mask=pulse['masks'][port] if port<len(pulse['masks']) else 0)
                            bounded(client.advance,pulse['frames'],reference=self.reference)
                        for port in range(5):bounded(client.call,'set_input',port=port,mask=0)
                        elapsed+=count;status=bounded(client.call,'status');summary=bounded(client.capture_summary)
                        require(summary['complete'],'Replay capture capacity/readability lost')
                        added=[]
                        while source_count<summary['identity_count']:
                            page=bounded(client.capture_identities,source_count,256,summary['retired_instructions'],capture_profile='extended')
                            metadata={k:v for k,v in page.items() if k not in {'schema','identity_encoding','offset','limit','next_offset','done','sources'}}
                            require(metadata=={k:v for k,v in summary.items() if k!='schema'},'Replay stored-identity epoch changed')
                            for row in page['sources']:_row(row,source_count);source_count+=1;added.append(row)
                        settled=bounded(client.call,'status')
                        require(_quiescence_projection(status)==_quiescence_projection(settled),
                                'Guest changed during paused capture identity reads')
                        novel={_key(row) for row in added}-known;known.update(novel)
                        require(len(known)<=limits['max_identities'],'Executed identity union exceeds bound')
                        if novel:last=elapsed
                        wall=time.monotonic()-started
                        chunk=dict(index=chunk_count,frames=count,elapsed_seconds=wall,runs=runs,summary=summary,
                                   sources=added,new_keys=len(novel))
                        require(chunk_count<MAX_CHUNKS,'Replay chunk count exceeded')
                        raw_chunk=ex._encoded(chunk)
                        require(len(raw_chunk)<=ex.MAX_JSON_BYTES and trace.tell()+len(raw_chunk)<=ex.MAX_ARTIFACT_BYTES,
                                'Replay chunk trace exceeds supported byte bounds')
                        trace.write(raw_chunk);trace.flush();os.fsync(trace.fileno());chunk_count+=1
                        should_save=(request['kind']=='baseline' and (elapsed%request['seed_interval_frames']==0 or elapsed==request['frames']))
                        if should_save:
                            name='seed-%08d.pcec'%elapsed
                            saved.append(self._save(client,checkpoints,name,offset+count,invoke=bounded))
                    require(chunk_count,'Replay wall deadline expired without guest work')
                    if request['kind']=='trial':saved.append(self._save(client,checkpoints,'final.pcec',request['recording_start']+elapsed))
                    after=client.call('status');client.call('quit')
                require(process.wait(timeout=10)==0,'Owned replay host faulted')
                later=project.verify(self.descriptor)
                require(checked['identities']==later['identities'] and checked['tool_identity']==later['tool_identity'],
                        'Replay source/package changed while host was active')
                check(parent)
                return dict(before=before,status=after,capture=str(capture),final_report=str(stdout_path),
                    checkpoint=saved[-1]['checkpoint']['path'],saved=saved,chunk_count=chunk_count,
                    chunk_trace=pin(case/'chunks.jsonl'),stop_reason=reason,
                    elapsed_seconds=wall,natural_quit=True,
                    evidence=dict(launch=str(case/'launch.json'),wire=str(case/'wire.jsonl'),stderr=str(stderr_path),
                                  imported_checkpoint=str(checkpoints/'parent.pcec'),chunks=str(case/'chunks.jsonl')))

    @staticmethod
    def _save(client,directory,name,input_frame,*,invoke=None):
        invoke=invoke or (lambda method,*args,**kwargs:method(*args,**kwargs))
        for port in range(5):invoke(client.call,'set_input',port=port,mask=0)
        before=invoke(client.call,'status');require(before.get('paused') is True and before.get('local_paused') is False,
                                             'Checkpoint requires settled network pause')
        reply=invoke(client.call,'save_checkpoint',name=name);after=invoke(client.call,'status')
        require(_quiescence_projection(before)==_quiescence_projection(after),'Guest changed during checkpoint save')
        require(reply.get('ok') is True,'Checkpoint save refused')
        row=dict(path=str(directory/name),metadata=reply['checkpoint'],input_frame=input_frame)
        _saved(row,before,directory.parent)
        return dict(checkpoint=row,status=after)


def _host_detail(case):
    """The host's own last stderr line; a refused launch otherwise looks like a reset socket."""
    try:lines=(case/'stderr.log').read_bytes()[-65536:].decode('utf-8','replace').splitlines()
    except OSError:return ''
    lines=[line.strip() for line in lines if line.strip() and not line.startswith('PCE_DEV_PORT=')]
    return ' | host stderr: '+lines[-1][:500] if lines else ''


def _failure_reason(directory,state):
    if state['status']!='failed' or not state['attempts']:return None
    receipt=directory/'cases'/('attempt-%08d'%(state['attempts']-1))/'receipt.json'
    try:return read(receipt).get('reason')
    except (OSError,ValueError):return None


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path);p.add_argument('--descriptor',type=Path,required=True);p.add_argument('--build',type=Path,required=True)
    p.add_argument('--seed',type=Path);p.add_argument('--recording',type=Path)
    for name,default in [('baseline-start-frame',0),('seed-interval-frames',300),('trials-per-cohort',4),('random-seed',1),
                         ('chunk-frames',300),('min-frames',18000),('stagnation-frames',1800),('max-frames',36000),
                         ('max-identities',65536),('hold-frames',30),('movie-stagnation-frames',36000)]:p.add_argument('--'+name,type=int,default=default)
    p.add_argument('--baseline-frames',type=int);p.add_argument('--min-wall-seconds',type=float,default=0);p.add_argument('--max-wall-seconds',type=float,default=600)
    p.add_argument('--reference',action='store_true');p.add_argument('--capture-limit',type=int,default=65536)
    p.add_argument('--max-trials',type=int);p.add_argument('--recover-interrupted',action='store_true')
    a=p.parse_args(argv)
    if a.seed is not None:
        require(a.recording is not None,'Initialization requires recording')
        options={k:getattr(a,k) for k in ('baseline_start_frame','baseline_frames','seed_interval_frames','trials_per_cohort','random_seed',
            'chunk_frames','min_frames','stagnation_frames','max_frames','min_wall_seconds','max_wall_seconds','max_identities','hold_frames',
            'movie_stagnation_frames')}
        initialize(a.directory,binding=package_binding(a.descriptor,a.build),seed_checkpoint=a.seed,recording_path=a.recording,**options)
    else:require(read(a.directory/'config.json')['binding']==package_binding(a.descriptor,a.build),'Resume selects another package')
    state=run(a.directory,ReplayTCPRunner(a.descriptor,a.build,reference=a.reference,capture_limit=a.capture_limit),
              max_trials=a.max_trials,recover_interrupted=a.recover_interrupted)
    baseline=state['results'][0] if state['results'] else {}
    print(json.dumps(dict(status=state['status'],trials=state['accepted_trials'],seeds=len(state['seeds']),identities=len(state['coverage']),
                          movie_stagnation=baseline.get('movie_stagnation'),failure=_failure_reason(a.directory,state))))
    return 0 if state['status'] in ('pending','complete') else 2


if __name__=='__main__':raise SystemExit(main())
