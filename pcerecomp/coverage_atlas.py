"""Private, source-bound advisory coverage interchange; never emission input.

An atlas describes reported evidence, not a certified execution capture. Source
bytes stay outside the document. PCE physical addresses do not imply file offsets.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from .capture import U64, integer
from .snapshots import SnapshotStore

FORMAT='pce-coverage-atlas-1'
MAX_SOURCE_BYTES=8*1024*1024*1024
MAX_ATLAS_BYTES=64*1024*1024
MAX_RANGES=1048576
MAX_IDENTITIES=1048576
MAX_INPUTS=8192
_LABEL=re.compile(r'[a-z][a-z0-9_-]{0,63}')
_SHA=re.compile(r'[0-9a-f]{64}')


class _BoundFile:
    """A bounded streaming pin, including bounded fresh seal checks."""
    def __init__(self,path,maximum):
        from .snapshots import _read
        self.path=Path(path).absolute();self.maximum=maximum
        self._pin,_=_read(self.path,retain=False,maximum=maximum)
        self.snapshot=self._pin.snapshot

    def revalidate(self):
        from .snapshots import _read
        pin,_=_read(self.path,retain=False,maximum=self.maximum)
        if (pin.target!=self._pin.target or pin.snapshot.sha256!=self.snapshot.sha256
                or pin.snapshot.size_bytes!=self.snapshot.size_bytes):
            raise ValueError('Atlas bound input changed')


def _fields(value,required,name):
    if type(value) is not dict or set(value)!=set(required):
        raise ValueError('Invalid atlas '+name+' fields')


def _digest(value):
    if type(value) is not str or not _SHA.fullmatch(value):raise ValueError('Atlas requires lowercase SHA256')
    return value


def _labels(value):
    if (type(value) is not list or len(value)>64 or
            any(type(v) is not str or not _LABEL.fullmatch(v) for v in value) or value!=sorted(set(value))):
        raise ValueError('Atlas labels require bounded sorted unique names')


def _source(path):
    path=Path(path)
    integer(path.stat().st_size,MAX_SOURCE_BYTES,'atlas source bytes',1)
    store=_BoundFile(path,MAX_SOURCE_BYTES);pin=store.snapshot
    return dict(sha256=pin.sha256,size_bytes=pin.size_bytes,
                coordinate='raw-file-byte-offset',normalization='none'),store


def _json(raw):
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result:raise ValueError('Duplicate atlas JSON key')
            result[key]=value
        return result
    def constant(value):raise ValueError('Non-finite atlas JSON value')
    try:return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=constant)
    except (UnicodeError,RecursionError) as error:raise ValueError('Invalid atlas UTF-8 JSON') from error


def canonical_bytes(value):
    """Canonical transport bytes, also used by the PNG and local viewer."""
    try:raw=(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)+'\n').encode('utf-8')
    except (TypeError,ValueError,RecursionError) as error:raise ValueError('Atlas requires finite JSON data') from error
    if len(raw)>MAX_ATLAS_BYTES:raise ValueError('Atlas exceeds transport byte bound')
    return raw


def validate_atlas(value,source_path=None):
    """Validate structure/bindings, without upgrading reported evidence to proof."""
    value=_json(canonical_bytes(value))
    _fields(value,{'format','schema','execution_evidence','advisory','source','producer','inputs','ranges','identities','extensions'},'document')
    if (value['format']!=FORMAT or type(value['schema']) is not int or value['schema']!=1
            or value['execution_evidence'] is not False or value['advisory'] is not True):
        raise ValueError('Unsupported advisory atlas contract')
    source=value['source'];_fields(source,{'sha256','size_bytes','coordinate','normalization'},'source')
    _digest(source['sha256']);size=integer(source['size_bytes'],MAX_SOURCE_BYTES,'atlas source bytes',1)
    if source['coordinate']!='raw-file-byte-offset' or source['normalization']!='none':raise ValueError('Unsupported atlas source coordinates')
    producer=value['producer'];_fields(producer,{'name','revision','source_sha256'},'producer')
    if type(producer['name']) is not str or not 1<=len(producer['name'])<=128:raise ValueError('Invalid atlas producer')
    if producer['revision'] is not None and (type(producer['revision']) is not str or not re.fullmatch('[0-9a-f]{40}',producer['revision'])):raise ValueError('Invalid atlas producer revision')
    if producer['source_sha256'] is not None:_digest(producer['source_sha256'])
    inputs=value['inputs']
    if type(inputs) is not list or len(inputs)>MAX_INPUTS:raise ValueError('Atlas input count exceeds bound')
    digests=[]
    for item in inputs:
        _fields(item,{'kind','sha256','size_bytes','metadata'},'input')
        if type(item['kind']) is not str or not _LABEL.fullmatch(item['kind']):raise ValueError('Invalid atlas input kind')
        digests.append(_digest(item['sha256']));integer(item['size_bytes'],U64,'atlas input bytes')
        if type(item['metadata']) is not dict:raise ValueError('Atlas input metadata must be an object')
    if digests!=sorted(set(digests)):raise ValueError('Atlas inputs require sorted unique SHA256')
    input_set=set(digests)
    ranges=value['ranges']
    if type(ranges) is not list or len(ranges)>MAX_RANGES:raise ValueError('Atlas range count exceeds bound')
    end=0
    for span in ranges:
        _fields(span,{'start','length','nature','evidence','counts'},'range')
        start=integer(span['start'],size-1,'atlas range start');length=integer(span['length'],size-start,'atlas range length',1)
        if start<end:raise ValueError('Atlas ranges must be sorted and nonoverlapping')
        end=start+length;_labels(span['nature']);_labels(span['evidence'])
        if not span['nature']:raise ValueError('Atlas range requires a nature')
        if type(span['counts']) is not dict or len(span['counts'])>64:raise ValueError('Invalid atlas range counts')
        for key,count in span['counts'].items():
            if type(key) is not str or not _LABEL.fullmatch(key):raise ValueError('Invalid atlas count label')
            integer(count,U64,'atlas reported count')
    identities=value['identities']
    if type(identities) is not list or len(identities)>MAX_IDENTITIES:raise ValueError('Atlas identity count exceeds bound')
    keys=[]
    for item in identities:
        _fields(item,{'pc','mpr','data','physical','native_hits','interpreted_hits','source_offsets','evidence','input_sha256s','contributions'},'identity')
        pc=integer(item['pc'],65535,'atlas logical PC')
        if type(item['mpr']) is not list or len(item['mpr'])!=8:raise ValueError('Atlas identity requires all eight MPRs')
        for byte in item['mpr']:integer(byte,255,'atlas MPR')
        data=item['data'];physical=item['physical']
        if type(data) is not list or not 1<=len(data)<=7 or type(physical) is not list or len(physical)!=len(data):raise ValueError('Invalid atlas instruction witnesses')
        for i,byte in enumerate(data):
            integer(byte,255,'atlas instruction byte');integer(physical[i],0x1fffff,'atlas physical byte')
            addr=(pc+i)&65535
            if physical[i]!=(item['mpr'][addr>>13]<<13 | (addr&8191)):raise ValueError('Atlas identity physical/MPR mismatch')
        # The canonical capture decoder checks length/opcode, independently of offsets.
        from .isa import decode
        try:ins=decode(lambda address:data[(address-pc)&65535],pc,item['mpr'])
        except (IndexError,ValueError) as error:raise ValueError('Invalid atlas instruction decoding') from error
        if list(ins.data)!=data:raise ValueError('Atlas identity instruction length mismatch')
        for tier in ('native_hits','interpreted_hits'):integer(item[tier],U64,'atlas historical hits')
        if not 0<item['native_hits']+item['interpreted_hits']<=U64:raise ValueError('Atlas identity requires bounded reported hits')
        offsets=item['source_offsets']
        if offsets is not None:
            if type(offsets) is not list or len(offsets)!=len(data):raise ValueError('Atlas source offsets require all instruction bytes')
            for offset in offsets:integer(offset,size-1,'atlas source byte offset')
        _labels(item['evidence'])
        refs=item['input_sha256s']
        if (type(refs) is not list or not refs or any(type(ref) is not str or not _SHA.fullmatch(ref) for ref in refs)
                or refs!=sorted(set(refs)) or not set(refs)<=input_set):raise ValueError('Atlas identity input lineage mismatch')
        rows=item['contributions']
        if type(rows) is not list or len(rows)!=len(refs):raise ValueError('Atlas identity contributions require all original inputs')
        sums=dict(native_hits=0,interpreted_hits=0);seen=[]
        for row in rows:
            _fields(row,{'input_sha256','native_hits','interpreted_hits'},'contribution');seen.append(_digest(row['input_sha256']))
            for tier in sums:sums[tier]+=integer(row[tier],U64,'atlas contribution hits')
            if row['native_hits']+row['interpreted_hits']==0:raise ValueError('Empty atlas contribution')
        if seen!=refs or any(sums[tier]!=item[tier] for tier in sums):raise ValueError('Atlas contribution counts disagree')
        keys.append((tuple(item['mpr']),pc,tuple(data)))
    if keys!=sorted(set(keys)):raise ValueError('Atlas identities require full-context canonical unique order')
    if type(value['extensions']) is not dict:raise ValueError('Atlas extensions must be an object')
    if 'composition' in value['extensions']:
        from .coverage_composition import _validate_extension
        _validate_extension(value)
    if 'static' in value['extensions']:
        from .coverage_static import _validate_extension
        _validate_extension(value)
    if source_path is not None:
        actual,store=_source(source_path)
        if actual!=source:raise ValueError('Atlas source SHA256/size mismatch')
        with Path(source_path).open('rb') as stream:
            documents=[value]
            if 'composition' in value['extensions']:
                documents.extend(layer['document'] for layer in value['extensions']['composition']['layers'])
            for document in documents:
                for item in document['identities']:
                    if item['source_offsets'] is not None:
                        for offset,byte in zip(item['source_offsets'],item['data']):
                            stream.seek(offset)
                            if stream.read(1)!=bytes([byte]):raise ValueError('Atlas source witness byte mismatch')
                if 'static' in document['extensions']:
                    from .coverage_static import _validate_source
                    _validate_source(document,source_path)
        store.revalidate()
    return value


def load_atlas(path,source_path=None):
    store=SnapshotStore();snapshot=store.read_json(path,max_bytes=MAX_ATLAS_BYTES)
    value=validate_atlas(snapshot.value,source_path)
    if snapshot.raw!=canonical_bytes(value):raise ValueError('Atlas file requires canonical JSON and LF')
    store.revalidate();return value


def write_atlas(value,out):
    value=validate_atlas(value)
    with Path(out).open('xb') as stream:stream.write(canonical_bytes(value))
    return value


def _base(source):
    return dict(format=FORMAT,schema=1,execution_evidence=False,advisory=True,source=source,
        producer=dict(name='pcenginerecomp',revision=None,source_sha256=None),
        inputs=[],ranges=[],identities=[],extensions={})


def _ranges(identities):
    """Sweep explicit byte projections; counts describe per-byte historical use."""
    events={}
    for item in identities:
        offsets=item['source_offsets']
        if offsets is None:continue
        for offset in set(offsets):
            for point,sign in ((offset,1),(offset+1,-1)):
                change=events.setdefault(point,[0,0,0])
                change[0]+=sign;change[1]+=sign*item['native_hits'];change[2]+=sign*item['interpreted_hits']
    result=[];active=[0,0,0];previous=None
    for point,change in sorted(events.items()):
        if previous is not None and point>previous and active[0]:
            counts=dict(historical_native_hits=active[1],historical_interpreted_hits=active[2])
            if any(count>U64 for count in counts.values()):raise ValueError('Atlas byte-use counters overflow')
            row=dict(start=previous,length=point-previous,nature=['code-observed'],evidence=['caller-linear-projection','capture-historical'],counts=counts)
            if result and all(result[-1][key]==row[key] for key in ('nature','evidence','counts')) and result[-1]['start']+result[-1]['length']==previous:result[-1]['length']+=row['length']
            else:result.append(row)
        active=[a+b for a,b in zip(active,change)];previous=point
    return result


def export_atlas(source_path,*,capture_path=None,history_path=None,physical_base=None):
    """Export authenticated input metadata as advisory, never fresh execution.

    ``physical_base`` is an explicit caller-declared linear file projection,
    not a verified mapper/disc model. Without it no byte links are inferred.
    """
    if capture_path is not None and history_path is not None:raise ValueError('Choose capture or history atlas input')
    if physical_base is not None:integer(physical_base,0x1fffff,'atlas physical base')
    source,source_store=_source(source_path);value=_base(source)
    from .project import source_identity
    tool=source_identity(Path(__file__).resolve().parent.parent)
    value['producer'].update(revision=tool['revision'],source_sha256=tool['source_sha256'])
    rows=[];input_store=None;admitted=None
    if capture_path is not None:
        from .capture import load_capture,MAX_EXTENDED_CAPTURE_BYTES
        capture,digest=load_capture(capture_path);input_store=_BoundFile(capture_path,MAX_EXTENDED_CAPTURE_BYTES);pin=input_store.snapshot
        if pin.sha256!=digest:raise ValueError('Atlas capture changed during input admission')
        metadata={key:deepcopy(child) for key,child in capture.items() if key!='observations'}
        value['inputs']=[dict(kind='capture',sha256=digest,size_bytes=pin.size_bytes,metadata=metadata)]
        for item in capture['observations']:
            rows.append(deepcopy(item)|dict(contributions=[dict(input_sha256=digest,native_hits=item['native_hits'],interpreted_hits=item['interpreted_hits'])]))
    elif history_path is not None:
        from .history import load_history,MAX_SHARD_BYTES,_read
        admitted=load_history(history_path);index=admitted.index
        value['inputs']=[dict(kind='capture',sha256=item['sha256'],size_bytes=item['size_bytes'],
            metadata={k:deepcopy(v) for k,v in item.items() if k not in ('sha256','size_bytes')}) for item in admitted.input_metadata]
        value['inputs'].append(dict(kind='history-index',sha256=admitted.index_sha256,
            size_bytes=admitted.artifact_bindings['history.json']['size_bytes'],
            metadata=dict(format=index['format'],schema=index['schema'],accounting=admitted.accounting)))
        for item in index['catalogue']:
            name='catalogue/'+item['sha256']+'.jsonl';binding=admitted.artifact_bindings[name]
            raw,_=_read(binding['path'],MAX_SHARD_BYTES,expected=binding)
            rows.extend(_json(line) for line in raw.splitlines())
    value['inputs'].sort(key=lambda item:item['sha256'])
    with Path(source_path).open('rb') as stream:
        for row in rows:
            offsets=None
            if physical_base is not None:
                trial=[address-physical_base for address in row['physical']]
                if all(0<=offset<source['size_bytes'] for offset in trial):
                    matches=True
                    for offset,byte in zip(trial,row['data']):
                        stream.seek(offset)
                        if stream.read(1)!=bytes([byte]):matches=False;break
                    if matches:offsets=trial
            value['identities'].append({key:deepcopy(row[key]) for key in ('pc','mpr','data','physical','native_hits','interpreted_hits','contributions')}|
                dict(source_offsets=offsets,evidence=['capture-historical'],input_sha256s=[c['input_sha256'] for c in row['contributions']]))
    value['identities'].sort(key=lambda row:(row['mpr'],row['pc'],row['data']))
    value['ranges']=_ranges(value['identities'])
    value['extensions']['projection']=dict(kind='none' if physical_base is None else 'caller-declared-linear',
        physical_base=physical_base,unmapped_identities=sum(row['source_offsets'] is None for row in value['identities']),
        scope='Source offsets are an advisory caller projection, not proven bank or disc mapping. Counts describe retained historical inputs, never fresh work.')
    if input_store is not None:input_store.revalidate()
    if admitted is not None:admitted.revalidate()
    source_store.revalidate();return validate_atlas(value)
