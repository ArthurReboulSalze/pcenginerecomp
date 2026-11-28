"""Authored late-entry program: one added declaration removes one fallback."""
import json
from pathlib import Path

from pcerecomp import prepare, project, history
from pcerecomp.boot_sources import FORMAT


def prepare_fixture(output, *, history_inputs=0):
    if type(history_inputs) is not int or (history_inputs != 0 and not 257 <= history_inputs <= 4095):
        raise ValueError('History fixture requires zero or 257..4095 original model inputs')
    output=Path(output).absolute();output.mkdir(parents=True,exist_ok=False)
    mapping=[255]+[248]*7
    # Initialize two counters, spin until the high byte reaches FF, then write
    # a marker and stop in a guest loop. No debugger edits or firmware are used.
    code=bytes.fromhex('78 64 00 64 01 E6 00 A5 00 D0 FA E6 01 A5 01 C9 FF D0 F2 A9 77 85 02 80 FE')
    image=output/'authored.bin';image.write_bytes(code)
    offsets=[(0,1)]+[(offset,2) for offset in range(1,len(code),2)]
    histories={}
    if history_inputs:
        # Authored capture-format models test transport/provenance, not measured
        # historical execution. Fresh guest work is measured separately by TCP.
        raw=output/'model-captures';raw.mkdir()
        def model(selected,capacity):
            rows=[dict(pc=0x2800+offset,mpr=mapping,
                physical=list(range(0x1f0800+offset,0x1f0800+offset+size)),
                data=list(code[offset:offset+size]),native_hits=1,interpreted_hits=0)
                for offset,size in selected]
            return dict(schema=1,runtime_abi=project.ABI,capacity=capacity,complete=True,
                dropped_instructions=0,unreadable_instructions=0,
                retired_instructions=len(rows),observations=rows)
        originals=[]
        for index in range(history_inputs):
            path=raw/('original-'+str(index)+'.json')
            # Distinct producer capacity makes each original byte identity unique.
            path.write_text(json.dumps(model([item for item in offsets if item[0]!=19],64+index)),encoding='utf-8',newline='\n')
            originals.append(path)
        old=history.compose_history(originals,output/'source-history',capacity=64,history_version=3)
        late=raw/'late.json';late.write_text(json.dumps(model([(19,2)],64)),encoding='utf-8',newline='\n')
        new=history.compose_history([late],output/'destination-history',baseline_history=old.index_path,history_version=3)
        histories=dict(source=old,destination=new)
    result={}
    for name,missing in (('source',19),('destination',None)):
        roots=[dict(pc=0x2800+offset,mpr=mapping,selector=0,
                    source_offsets=list(range(offset,offset+size)))
               for offset,size in offsets if offset!=missing]
        declarations=output/(name+'-roots.json')
        declarations.write_text(json.dumps(dict(format=FORMAT,schema=1,kind='declared',execution_evidence=False,
            image=dict(kind='payload',sha256=project.sha256(image),physical_load=0x1f0800),roots=roots)),encoding='utf-8')
        spec=dict(schema=1,format=prepare.FORMAT,name='continuation-'+name,
            module=dict(kind='declared',path=str(declarations),partition_layout='stable'),
            payload=dict(path=str(image),physical_load=0x1f0800,pc=0x2800,mpr=mapping),
            runtime=dict(tier='hybrid',video='continuous',cd_unknown_status='fault',joypad=2,
                         region='usa',multitap='off',audio='on',audio_profile='filtered',audio_rate=48000),
            limits=dict(steps=10000000,ticks=100000000,wall_seconds=120))
        if history_inputs:
            spec['module']=dict(kind='history',path=str(histories[name].index_path),
                history_version=3,capacity=64,partition_layout='stable')
        recipe=output/(name+'.toml');recipe.write_text(prepare._toml(spec),encoding='utf-8')
        directory=output/name;prepare.prepare_project(recipe,directory)
        result[name]=dict(descriptor=directory/'project.toml',
            observations=directory/('observation-history/history.json' if history_inputs else 'declarations/roots.json'))
        if history_inputs:
            admitted=history.load_history(result[name]['observations'])
            expected=history_inputs+(name=='destination')
            if len(admitted.index['inputs'])!=expected:raise ValueError('Model original input count changed')
            for item in admitted.index['inputs']:
                source=histories[name].index_path.parent/'captures'/(item['sha256']+'.json')
                if source.read_bytes()!=(admitted.index_path.parent/'captures'/source.name).read_bytes():
                    raise ValueError('Original model bytes changed during preparation')
    return result
