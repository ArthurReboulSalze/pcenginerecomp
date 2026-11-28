"""Benchmark real lowering-proof reuse on large authored, never-executed graphs."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pcerecomp import checkpoint_continuation, prepare, project
from pcerecomp.boot_sources import FORMAT

spec=importlib.util.spec_from_file_location('continuation_benchmark',ROOT/'examples/checkpoint-continuation/workflow.py')
workflow=importlib.util.module_from_spec(spec);spec.loader.exec_module(workflow)


def authored_graphs(output,source_identities=8192):
    """Declare independent NOP roots, without inventing execution captures."""
    if type(source_identities) is not int or source_identities not in (1024,8192,32768):
        raise ValueError('Authored source size must be 1024, 8192 or 32768 identities')
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    mapping=[255,248,128,129,130,131,132,0]
    contextual=source_identities==32768
    image_bytes=16384 if contextual else source_identities*2
    image=output/'authored-nops.bin';image.write_bytes(bytes((0xEA,))*image_bytes)
    result={}
    for name,count in (('source',source_identities),('destination',source_identities*2)):
        declaration=output/(name+'-roots.json')
        if contextual:
            # Fetch slots 2/3 always map the same authored 16 KiB payload.
            # Only unused slot 6 varies, creating distinct complete-MPR source
            # identities without claiming additional source bytes or execution.
            roots=[]
            for offset in range(count):
                source_offset=offset%16384;context=mapping.copy();context[6]=0x84+offset//16384
                roots.append(dict(pc=0x4000+source_offset,mpr=context,selector=0,source_offsets=[source_offset]))
        else:
            roots=[dict(pc=0x4000+offset,mpr=mapping,selector=0,source_offsets=[offset]) for offset in range(count)]
        document=dict(format=FORMAT,schema=1,kind='declared',execution_evidence=False,
            image=dict(kind='payload',sha256=project.sha256(image),physical_load=0x100000),roots=roots)
        declaration.write_text(json.dumps(document,separators=(',',':'))+'\n',encoding='utf-8',newline='\n')
        recipe=dict(schema=1,format=prepare.FORMAT,name='authored-lowering-'+name,
            module=dict(kind='declared',path=str(declaration),partition_layout='shared',partition_size=1024,operand_sharing=True),
            payload=dict(path=str(image),physical_load=0x100000,pc=0x4000,mpr=mapping),
            runtime=dict(tier='native',video='snapshot',audio='off',cd_unknown_status='fault',joypad=2,region='usa',multitap='off'),
            limits=dict(steps=1,ticks=1000,wall_seconds=1))
        recipe_path=output/(name+'.toml');recipe_path.write_text(prepare._toml(recipe),encoding='utf-8',newline='\n')
        consumer=output/name;prepare.prepare_project(recipe_path,consumer)
        descriptor=consumer/'project.toml';checked=project.verify(descriptor)
        manifest=project._module_manifest(checked['files']['module_manifest'])
        workflow.require(manifest['native_instructions_emitted']==count,'Authored identity count changed during preparation')
        result[name]=dict(descriptor=descriptor,observations=checked['files']['module_declared_roots'])
    return result


def benchmark(output,*,source_identities=8192):
    output=Path(output).absolute()
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise ValueError('Choose a new report file in an existing directory')
    record=dict(schema=1,passed=False,tool_before=project.source_identity(ROOT),
        script_sha256=project.sha256(Path(__file__)),workflow_sha256=project.sha256(ROOT/'examples/checkpoint-continuation/workflow.py'),
        source_identities=source_identities,destination_identities=source_identities*2,
        compiled=False,executed=False,execution_evidence=False,
        scope='Authored static declarations; original complete lowering gate and operation-local proof reuse. No compiler, guest, retail, checkpoint portability or game-performance qualification.')
    if source_identities==32768:
        record['identity_fixture']=dict(payload_bytes=16384,source_mpr_contexts=2,destination_mpr_contexts=4,
            varying_unused_mpr_slot=6,first_unused_bank=0x84,fetch_mpr_slots={'2':0x80,'3':0x81})
    started=time.monotonic();temporary=None
    try:
        with tempfile.TemporaryDirectory(prefix='pce-lowering-benchmark-') as name:
            temporary=Path(name).resolve()
            workflow.require(temporary.parent==Path(tempfile.gettempdir()).resolve() and temporary.name.startswith('pce-lowering-benchmark-'),
                'Temporary output escaped its explicitly owned scratch directory')
            record['temporary_root']=str(temporary)
            prepare_started=time.perf_counter_ns();fixtures=authored_graphs(temporary/'graphs',source_identities)
            record['preparation_ns']=time.perf_counter_ns()-prepare_started
            files=[p for p in temporary.rglob('*') if p.is_file()]
            record['prepared_graph_files']=len(files);record['prepared_graph_bytes']=sum(p.stat().st_size for p in files)
            record['lowering']=workflow.benchmark_lowering(fixtures,temporary/'lowering-report.json',fresh_gate=checkpoint_continuation._reemit_fresh)
            record['lowering_report_sha256']=project.sha256(temporary/'lowering-report.json')
            record['tool_after']=project.source_identity(ROOT)
            workflow.require(record['tool_before']==record['tool_after'],'SDK changed during benchmark')
        workflow.require(not temporary.exists(),'Owned temporary authored output remains')
        record['temporary_originals_retired']=True;record['passed']=True
    except BaseException as error:
        record['error']=dict(type=type(error).__name__,message=str(error));raise
    finally:
        record['elapsed_seconds']=time.monotonic()-started
        if temporary is not None:record['temporary_originals_retired']=not temporary.exists()
        with output.open('x',encoding='utf-8',newline='\n') as stream:json.dump(record,stream,indent=2);stream.write('\n')
    return record


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True,help='New compact JSON report; authored temporary graphs are removed')
    parser.add_argument('--source-identities',type=int,choices=(1024,8192,32768),default=8192,help='Declared source size; destination has twice as many roots. 32768 uses two/four full-MPR contexts over one 16 KiB image')
    args=parser.parse_args();result=benchmark(args.out,source_identities=args.source_identities)
    print(json.dumps(dict(passed=result['passed'],source_identities=result['source_identities'],destination_identities=result['destination_identities'],
        elapsed_seconds=result['elapsed_seconds'],prepared_graph_bytes=result.get('prepared_graph_bytes')),indent=2))

if __name__=='__main__':main()
