"""Authored TCP input exploration, source-bound atlas transport and typed parity."""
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
from pcerecomp.coverage_atlas import canonical_bytes,export_atlas,write_atlas
from pcerecomp.coverage_png import export_png,import_png
from pcerecomp.coverage_viewer import write_viewer
from pcerecomp.coverage_analysis import analyze_atlas
from scripts.dev_explore import package_binding,initialize,explore,TCPRunner
from scripts.dev_route import validate_plan
from examples.widescreen.workflow import session

spec=importlib.util.spec_from_file_location('coverage_authored_fixture',ROOT/'examples/checkpoint-continuation/fixture.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)


def require(ok,message):
    if not ok:raise ValueError(message)


def qualify(output,toolchain_root):
    output=Path(output).absolute();output.mkdir(parents=True,exist_ok=False)
    producers=['examples/coverage-explorer/workflow.py','examples/checkpoint-continuation/fixture.py',
               'examples/widescreen/workflow.py','scripts/dev_explore.py','scripts/dev_route.py',
               'scripts/dev_client.py','scripts/dev_journal.py']
    started=time.monotonic()
    report=dict(schema=1,passed=False,tool=project.source_identity(ROOT),
        producers={name:project.sha256(ROOT/name) for name in producers},
        scope='Authored same-package input exploration and atlas interchange; no retail, hardware, forced branch/IRQ or campaign claim')
    try:
        row=fixture.prepare_fixture(output/'inputs')['destination']
        descriptor=row['descriptor'];build=output/'build';bundle=Path(toolchain_root).resolve(strict=True)
        project.build(descriptor,build,generator='Ninja',recoverable=True,recovery_toolchain_root=bundle,
            cmake_args=['-DCMAKE_CXX_COMPILER='+str(bundle/'bin/clang++.exe'),
                        '-DCMAKE_MAKE_PROGRAM='+str(bundle/'bin/ninja.exe')])
        report['build_receipt_sha256']=project.sha256(build/'build-receipt.json')
        checked=project.verify(descriptor);image=checked['files']['payload']
        checkpoints=output/'checkpoints';checkpoints.mkdir()
        runs=output/'runs';runs.mkdir()
        command=project.prepare_launch(descriptor,build,dev_port=0,start_paused=True,
            checkpoint_dir=checkpoints,reference_enabled=True)['command']
        environment=dict(os.environ,SDL_VIDEODRIVER='dummy',SDL_RENDER_DRIVER='software',SDL_AUDIODRIVER='dummy')
        with session(command+['--audio-out',str(runs/'prefix.wav')],runs,'seed',environment) as client:
            client.advance(1)
            report['seed']=client.call('save_checkpoint',name='seed.pcec')['checkpoint']
        seed=checkpoints/'seed.pcec'
        require(report['seed']['native_steps']==25579 and report['seed']['interpreter_steps']==0,'Unexpected authored prefix')
        require(report['seed']['pending_pcm_frames']==39 and report['seed']['source_wav_frames']==759,'Nonempty PCM/WAV origin changed')
        choices=[dict(port=0,mask=0,frames=12),dict(port=0,mask=1,frames=12)]
        frontier=output/'frontier'
        initialize(frontier,binding=package_binding(descriptor,build),seed_checkpoint=seed,
            choices=choices,max_cases=2,max_depth=1,max_frames=24)
        state=explore(frontier,TCPRunner(descriptor,build))
        require(state['claimed_cases']==2 and state['accepted_frames']==24,'Input forks did not complete')
        before_claims=state['claimed_cases']
        def no_new_work(*args):raise ValueError('Completed resume executed new work')
        resumed=explore(frontier,no_new_work)
        require(resumed['claimed_cases']==before_claims,'Resume relabelled imported work')
        nodes=[]
        for node in state['nodes']:
            receipt_path=Path(node['attempts'][-1]['receipt']['path'])
            receipt=json.loads(receipt_path.read_text())
            result=receipt['result'];fresh=result['fresh_work']
            require(fresh['native_steps']==329343 and fresh['interpreter_steps']==0 and result['guard_misses']==0,'Unexpected fresh native work')
            nodes.append(dict(receipt=str(receipt_path),receipt_sha256=project.sha256(receipt_path),
                checkpoint=result['artifacts']['checkpoint'],capture=result['artifacts']['capture'],fresh=fresh,
                imported_origin=result['imported_origin'],imported_audio=result['imported_audio']))
        report['nodes']=nodes
        reference_case=output/'reference';reference_case.mkdir()
        plan=validate_plan(dict(schema=2,max_frames=12,max_seconds=30,
            steps=[dict(op='pulse',**choices[0]),dict(op='checkpoint',name='child.pcec')]))
        reference=TCPRunner(descriptor,build,reference=True)(seed,plan,reference_case)
        capture,_=load_capture(reference['capture'])
        require(capture['retired_instructions']==329343 and sum(r['native_hits'] for r in capture['observations'])==0,'Unexpected reference work')
        def counts(path):
            value,_=load_capture(path)
            return sorted((r['pc'],r['mpr'],r['physical'],r['data'],r['native_hits']+r['interpreted_hits']) for r in value['observations'])
        require(counts(nodes[0]['capture']['path'])==counts(reference['capture']),'Native/reference full source counts differ')
        # Diagnostics deliberately refuse output inside the producer SDK. Keep
        # original paths intact, archive all diagnostic bytes, then retire the
        # owned temporary scope. Archived paths are not live admitted reports.
        with tempfile.TemporaryDirectory(prefix='pce-coverage-inspection-') as folder:
            diagnostic=Path(folder);inspections={}
            for name,checkpoint in [('native',Path(nodes[0]['checkpoint']['path'])),('reference',Path(reference['checkpoint']))]:
                target=diagnostic/name
                project.inspect_checkpoint(descriptor,build,checkpoint,target,
                    expected_checkpoint_sha256=project.sha256(checkpoint),reference_enabled=True)
                inspections[name]=target
            compared=project.compare_checkpoint_inspections(inspections['native'],inspections['reference'],diagnostic/'comparison',
                expected_left_receipt_sha256=project.sha256(inspections['native']/'receipt.json'),
                expected_right_receipt_sha256=project.sha256(inspections['reference']/'receipt.json'),policy='tier-counters')
            require(compared['passed'] and compared['equal'],'Typed full HOST/CORE native/reference mismatch')
            members={p.relative_to(diagnostic).as_posix():dict(bytes=p.stat().st_size,sha256=project.sha256(p))
                     for p in diagnostic.rglob('*') if p.is_file()}
            archive=output/'typed-evidence.zip'
            with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_LZMA) as z:
                z.writestr('manifest.json',json.dumps(dict(original_root=str(diagnostic),files=members,
                    scope='Original typed diagnostic bytes; retired paths are not currently admitted reports'),sort_keys=True))
                for name in sorted(members):z.write(diagnostic/name,name)
            with zipfile.ZipFile(archive) as z:
                require(z.testzip() is None,'Typed evidence archive CRC failed')
                for name,entry in members.items():
                    raw=z.read(name)
                    require(raw==(diagnostic/name).read_bytes() and len(raw)==entry['bytes']
                            and hashlib.sha256(raw).hexdigest()==entry['sha256'],'Typed evidence archive differs')
            report['typed_evidence']=dict(archive=str(archive),sha256=project.sha256(archive),
                original_root=str(diagnostic),originals_retired=True,verified_files=len(members))
        atlas=export_atlas(image,capture_path=nodes[0]['capture']['path'],physical_base=0x1f0800)
        require(len(atlas['identities'])==10 and atlas['extensions']['projection']['unmapped_identities']==0,'Authored source projection differs')
        write_atlas(atlas,output/'coverage.json')
        export_png(atlas,output/'coverage.png',deepeel_compat=True)
        require(canonical_bytes(import_png(output/'coverage.png',image))==canonical_bytes(atlas),'PNG altered original evidence')
        viewer=write_viewer(atlas,output/'coverage.html')
        advice=analyze_atlas(atlas,image)
        (output/'advice.json').write_text(json.dumps(advice,indent=2)+'\n')
        require(report['tool']==project.source_identity(ROOT),'SDK changed during qualification')
        require(report['producers']=={name:project.sha256(ROOT/name) for name in producers},'Controller source changed')
        require(report['build_receipt_sha256']==project.sha256(build/'build-receipt.json'),'Producer receipt changed')
        require(project.sha256(seed)==report['seed']['sha256'],'Original seed changed')
        report.update(passed=True,frontier=dict(claimed_cases=state['claimed_cases'],
            accepted_frames=state['accepted_frames'],requested_frames=state['requested_frames'],
            full_source_identities=len(state['coverage']),resume_new_claims=resumed['claimed_cases']-before_claims),
            typed_comparison=compared,atlas_sha256=hashlib.sha256(canonical_bytes(atlas)).hexdigest(),viewer=viewer,
            reference=dict(capture_sha256=project.sha256(reference['capture']),checkpoint_sha256=project.sha256(reference['checkpoint']),
                fresh_native_steps=0,fresh_interpreter_steps=capture['retired_instructions']),
            imported_work_is_fresh=False,elapsed_seconds=time.monotonic()-started)
    except BaseException as error:
        report['error']=dict(type=type(error).__name__,message=str(error));raise
    finally:
        (output/'receipt.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--toolchain-root',type=Path,required=True)
    args=parser.parse_args();result=qualify(args.out,args.toolchain_root)
    print(json.dumps(dict(passed=result['passed'],elapsed_seconds=result['elapsed_seconds'])))
