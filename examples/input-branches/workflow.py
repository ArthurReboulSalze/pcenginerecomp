"""Qualify input-driven two-depth discovery and native RAM code variants."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from pcerecomp import project
from pcerecomp.capture import load_capture
from pcerecomp.feedback import prepare_feedback
from pcerecomp.coverage_atlas import canonical_bytes,export_atlas,write_atlas
from pcerecomp.coverage_png import export_png,import_png
from pcerecomp.coverage_viewer import write_viewer
from scripts.dev_explore import initialize,explore,package_binding,TCPRunner
from scripts.dev_route import validate_plan
from examples.widescreen.workflow import session

spec=importlib.util.spec_from_file_location('input_branch_fixture',Path(__file__).with_name('fixture.py'))
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
RANGES=((0x1F0040,6),(fixture.RAM_PHYSICAL,5))
CHOICES=[dict(port=0,mask=0,frames=1),dict(port=0,mask=1,frames=1)]


def require(value,message):
    if not value:raise ValueError(message)


def read(path):return json.loads(Path(path).read_bytes())


def build(descriptor,directory,bundle):
    return project.build(descriptor,directory,generator='Ninja',recoverable=True,recovery_toolchain_root=bundle,
        cmake_args=['-DCMAKE_CXX_COMPILER='+str(bundle/'bin/clang++.exe'),
                    '-DCMAKE_MAKE_PROGRAM='+str(bundle/'bin/ninja.exe')])


def memory_values(rows):
    return {row['address']+offset:byte for row in rows for offset,byte in enumerate(bytes.fromhex(row['data']))}


def check_memory(rows,bits):
    values=memory_values(rows);expected=fixture.expected(bits)
    for name,value in expected.items():
        require(values[0x1F0000+fixture.OFFSETS[name]]==value,'Literal guest RAM differs: '+name+' path '+str(bits))
    variant=0x22 if bits and bits[-1] else 0x11
    require(bytes(values[fixture.RAM_PHYSICAL+i] for i in range(5))==bytes([0xA9,variant,0x85,0x42,0x60]),
            'Guest-written RAM instruction variant differs')
    return expected


def seed(descriptor,built,directory):
    """Genuine own-package cold interpreter warmup, at completed-frame cuts."""
    directory.mkdir();checkpoints=directory/'checkpoints';checkpoints.mkdir()
    capture=directory/'prefix.capture.json'
    launch=project.prepare_launch(descriptor,built,dev_port=0,start_paused=True,reference_enabled=True,
        checkpoint_dir=checkpoints,code_capture=capture,capture_limit=65536)
    (directory/'launch.json').write_text(json.dumps(launch,indent=2)+'\n')
    env=dict(os.environ,SDL_VIDEODRIVER='dummy',SDL_RENDER_DRIVER='software',SDL_AUDIODRIVER='dummy')
    cuts=[]
    with session(launch['command'],directory,'cold',env) as client:
        for _ in range(16):
            client.advance(1,reference=True)
            status=client.call('status')
            rows=[dict(address=address,data=client.read_memory_block(address,length).hex()) for address,length in RANGES]
            values=memory_values(rows);cuts.append(dict(status=status,ranges=rows))
            if values[0x1F0000+fixture.OFFSETS['ready']]==1:break
        else:raise ValueError('Authored cold warmup did not become ready within 16 completed frames')
        check_memory(rows,[])
        require(status['host']['native_steps']==0 and status['host']['interpreter_steps']>0,'Cold prefix was not pure reference')
        metadata=client.call('save_checkpoint',name='seed.pcec')['checkpoint']
    prefix,_=load_capture(capture)
    require(prefix['complete'] and prefix['dropped_instructions']==prefix['unreadable_instructions']==0,'Lossy cold prefix capture')
    require(sum(row['native_hits'] for row in prefix['observations'])==0
            and prefix['retired_instructions']==metadata['interpreter_steps'],'Cold prefix source accounting differs')
    (directory/'cuts.json').write_text(json.dumps(cuts,indent=2)+'\n')
    return checkpoints/'seed.pcec',metadata


def paths(state):
    result={}
    for node in state['nodes']:
        result[node['id']]=([] if node['parent']=='seed' else result[node['parent']])+[node['choice']]
    require(set(map(tuple,result.values()))=={(0,),(1,),(0,0),(0,1),(1,0),(1,1)},'Two-depth input tree differs')
    return result


def node_receipts(state):
    return [read(node['attempts'][-1]['receipt']['path']) for node in state['nodes']]


def check_node(receipt,bits,*,reference):
    require(receipt['status']=='complete' and receipt['imported_work_is_fresh'] is False,'Node did not complete')
    result=receipt['result'];window=result['fresh_work']
    require(window['native_steps']==0 if reference else window['interpreter_steps']==0,'Wrong fresh execution tier')
    require(window['interpreter_steps']>0 if reference else window['native_steps']>0,'No fresh guest work')
    require(result['guard_misses']==0,'Unexpected source guard miss')
    memory=read(result['evidence']['memory']['path'])
    require(memory['read_only'] is True,'Missing read-only memory evidence')
    expected=check_memory(memory['ranges'],bits)
    return dict(path=bits,fresh=window,expected=expected,checkpoint=result['artifacts']['checkpoint'],
                capture=result['artifacts']['capture'],imported_origin=result['imported_origin'])


def source_counts(path):
    capture,_=load_capture(path)
    return sorted((row['pc'],row['mpr'],row['physical'],row['data'],row['native_hits']+row['interpreted_hits'])
                  for row in capture['observations'])


def archive_diagnostics(directory,out):
    members={path.relative_to(directory).as_posix():dict(bytes=path.stat().st_size,sha256=project.sha256(path))
             for path in directory.rglob('*') if path.is_file()}
    with zipfile.ZipFile(out,'x',compression=zipfile.ZIP_LZMA) as archive:
        archive.writestr('manifest.json',json.dumps(dict(original_root=str(directory),files=members,
            scope='Original typed diagnostics; archived paths are retired, not live admissions'),sort_keys=True))
        for name in sorted(members):archive.write(directory/name,name)
    with zipfile.ZipFile(out) as archive:
        require(archive.testzip() is None,'Typed archive CRC failure')
        for name,pin in members.items():
            raw=archive.read(name)
            require(raw==(directory/name).read_bytes() and len(raw)==pin['bytes']
                    and hashlib.sha256(raw).hexdigest()==pin['sha256'],'Typed archive byte mismatch')
    return dict(path=str(out),sha256=project.sha256(out),files=len(members),original_root=str(directory),originals_retired=True)


def qualify(output,toolchain_root):
    output=Path(output).absolute();output.mkdir(parents=True,exist_ok=False)
    producers=['examples/input-branches/fixture.py','examples/input-branches/workflow.py',
               'examples/widescreen/workflow.py','scripts/dev_explore.py','scripts/dev_client.py',
               'scripts/dev_route.py','scripts/dev_journal.py']
    started=time.monotonic();report=dict(schema=1,passed=False,tool=project.source_identity(ROOT),
        producers={name:project.sha256(ROOT/name) for name in producers},
        scope='Authored HuCard input-dependent two-depth forks, observed RAM variants and same-package native/reference parity; no retail, hardware, forced input state or cross-package checkpoint claim')
    try:
        bundle=Path(toolchain_root).resolve(strict=True)
        original=fixture.prepare_fixture(output/'source');source_build=output/'source-build'
        build(original['descriptor'],source_build,bundle)
        source_seed,source_metadata=seed(original['descriptor'],source_build,output/'source-seed')
        source_frontier=output/'source-frontier'
        initialize(source_frontier,binding=package_binding(original['descriptor'],source_build),seed_checkpoint=source_seed,
                   choices=CHOICES,max_cases=6,max_depth=2,max_frames=6,expand='all')
        source_state=explore(source_frontier,TCPRunner(original['descriptor'],source_build,reference=True,memory_ranges=RANGES))
        require(source_state['status']=='complete','Source reference tree did not complete')
        source_paths=paths(source_state);source_receipts=node_receipts(source_state)
        report['source_nodes']=[check_node(row,source_paths[index],reference=True) for index,row in enumerate(source_receipts)]
        captures=[Path(row['result']['artifacts']['capture']['path']) for row in source_receipts]
        variants=set()
        for path in captures:
            capture,_=load_capture(path)
            variants.update(tuple(row['data']) for row in capture['observations'] if row['pc']==fixture.RAM_PC and row['mpr']==fixture.MPR)
        require(variants=={(0xA9,0x11),(0xA9,0x22)},'Actual reference discovery missed a RAM source variant')
        feedback=output/'feedback';prepare_feedback(original['recipe'],captures,feedback,history_version=3)
        destination=feedback/'consumer/project.toml';destination_build=output/'destination-build'
        build(destination,destination_build,bundle)
        destination_seed,destination_metadata=seed(destination,destination_build,output/'destination-seed')
        require(project.sha256(source_seed)!=project.sha256(destination_seed),'Separate producers unexpectedly shared a checkpoint identity')
        native_frontier=output/'native-frontier'
        destination_binding=package_binding(destination,destination_build)
        initialize(native_frontier,binding=destination_binding,seed_checkpoint=destination_seed,
                   choices=CHOICES,max_cases=6,max_depth=2,max_frames=6,expand='all')
        native_state=explore(native_frontier,TCPRunner(destination,destination_build,memory_ranges=RANGES))
        require(native_state['status']=='complete','Native input tree did not complete')
        native_paths=paths(native_state);native_receipts=node_receipts(native_state)
        report['native_nodes']=[check_node(row,native_paths[index],reference=False) for index,row in enumerate(native_receipts)]
        def forbidden(*args):raise ValueError('Completed resume tried to execute a child')
        resumed=explore(native_frontier,forbidden)
        require(resumed['claimed_cases']==native_state['claimed_cases']==6,'Resume added claims')
        comparisons=[];reference_dir=output/'reference';reference_dir.mkdir()
        with tempfile.TemporaryDirectory(prefix='pce-input-branches-diagnostics-') as temporary:
            diagnostic=Path(temporary)
            for index,(node,native) in enumerate(zip(native_state['nodes'],native_receipts)):
                case=reference_dir/('case-%03d'%index);case.mkdir()
                choice=CHOICES[node['choice']]
                reference_frontier=case/'frontier'
                initialize(reference_frontier,binding=destination_binding,seed_checkpoint=Path(node['checkpoint']['path']),
                           choices=[choice],max_cases=1,max_depth=1,max_frames=1)
                reference_state=explore(reference_frontier,TCPRunner(destination,destination_build,reference=True,memory_ranges=RANGES))
                require(reference_state['status']=='complete','Reference fork failed')
                reference_receipt=node_receipts(reference_state)[0]
                check_node(reference_receipt,native_paths[index],reference=True)
                result=reference_receipt['result'];window=result['fresh_work']
                require(window['native_steps']==0 and window['interpreter_steps']==native['result']['fresh_work']['native_steps'],
                        'Independent fresh reference retirement counts differ')
                require(source_counts(result['artifacts']['capture']['path'])==source_counts(native['result']['artifacts']['capture']['path']),
                        'Full actual source-key/hit counts differ')
                targets={}
                for role,path in [('native',Path(native['result']['artifacts']['checkpoint']['path'])),('reference',Path(result['artifacts']['checkpoint']['path']))]:
                    target=diagnostic/('case-%03d-'%index+role)
                    project.inspect_checkpoint(destination,destination_build,path,target,
                        expected_checkpoint_sha256=project.sha256(path),reference_enabled=True)
                    targets[role]=target
                compared=project.compare_checkpoint_inspections(targets['native'],targets['reference'],diagnostic/('case-%03d-compare'%index),
                    expected_left_receipt_sha256=project.sha256(targets['native']/'receipt.json'),
                    expected_right_receipt_sha256=project.sha256(targets['reference']/'receipt.json'),policy='tier-counters')
                require(compared['passed'] and compared['equal'],'Typed whole HOST/CORE differs beyond four tier counters')
                comparisons.append(dict(node=index,path=native_paths[index],fresh=window,
                    reference_checkpoint=result['artifacts']['checkpoint'],reference_capture=result['artifacts']['capture'],
                    reference_receipt=reference_state['nodes'][0]['attempts'][-1]['receipt'],comparison=compared))
            report['typed_archive']=archive_diagnostics(diagnostic,output/'typed-evidence.zip')
        atlas=export_atlas(original['image'],history_path=feedback/'history/history.json',physical_base=0)
        require(atlas['extensions']['projection']['unmapped_identities']>=4,'RAM variants were incorrectly projected onto ROM bytes')
        write_atlas(atlas,output/'coverage.json');export_png(atlas,output/'coverage.png',deepeel_compat=True)
        require(canonical_bytes(import_png(output/'coverage.png',original['image']))==canonical_bytes(atlas),'Atlas PNG changed provenance')
        report['viewer']=write_viewer(atlas,output/'coverage.html')
        require(report['tool']==project.source_identity(ROOT),'SDK changed during authored qualification')
        require(report['producers']=={name:project.sha256(ROOT/name) for name in producers},'Authored controller source changed')
        report.update(passed=True,source_seed=source_metadata,destination_seed=destination_metadata,
            source_build_receipt_sha256=project.sha256(source_build/'build-receipt.json'),
            destination_build_receipt_sha256=project.sha256(destination_build/'build-receipt.json'),
            source_frontier=dict(claims=source_state['claimed_cases'],identities=len(source_state['coverage'])),
            native_frontier=dict(claims=native_state['claimed_cases'],identities=len(native_state['coverage']),resume_new_claims=0),
            reference_comparisons=comparisons,observed_ram_variants=[list(value) for value in sorted(variants)],
            imported_work_is_fresh=False,cross_package_checkpoint_used=False,elapsed_seconds=time.monotonic()-started)
    except BaseException as error:
        report['error']=dict(type=type(error).__name__,message=str(error));raise
    finally:
        (output/'receipt.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path);parser.add_argument('--toolchain-root',required=True,type=Path)
    args=parser.parse_args();result=qualify(args.out,args.toolchain_root)
    print(json.dumps(dict(passed=result['passed'],elapsed_seconds=result['elapsed_seconds'])))
