"""Hit-free advisory atlases from admitted declarations and static discovery.

Numeric originals are retained byte-for-byte. Source bytes are not embedded;
only instruction witnesses appear. Supplying the source replays the official
loader, including discovery derivation, rather than trusting cached CFG facts.
"""
import base64
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile

from . import coverage_atlas as atlas
from .capture import integer
from . import declarations,boot_sources,cartridge
from .isa import decode,physical

FORMAT='pce-static-coverage-atlas-1'
_REVERSE=bytes(sum(((value>>bit)&1)<<(7-bit) for bit in range(8)) for value in range(256))


def _producer():
    from .project import source_identity
    identity=source_identity(Path(__file__).resolve().parent.parent)
    return dict(name='pcenginerecomp-static-coverage',revision=identity['revision'],source_sha256=identity['source_sha256'])


def _documents(rows):
    result={};digests=[]
    if type(rows) is not list or not 1<=len(rows)<=3:raise ValueError('Static atlas requires one declaration or three discovery originals')
    for row in rows:
        atlas._fields(row,{'name','sha256','size_bytes','raw_base64'},'static original')
        if row['name'] not in ('declarations.json','discovery.json','roots.json','seed-roots.json') or row['name'] in result:raise ValueError('Invalid static original member name')
        atlas._digest(row['sha256']);integer(row['size_bytes'],declarations.MAX_DECLARATION_BYTES,'static original bytes',1)
        if type(row['raw_base64']) is not str:raise ValueError('Static original bytes require base64')
        try:raw=base64.b64decode(row['raw_base64'],validate=True)
        except ValueError as error:raise ValueError('Invalid static original base64') from error
        if len(raw)!=row['size_bytes'] or hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('Static original SHA256/size mismatch')
        result[row['name']]=(raw,atlas._json(raw));digests.append(row['name'])
    if digests!=sorted(digests):raise ValueError('Static originals require canonical member order')
    if set(result) not in ({'declarations.json'},{'discovery.json','roots.json','seed-roots.json'}):raise ValueError('Incomplete static original graph')
    return result


def _derive(source,producer,documents,provided,source_metadata):
    docs=_documents(documents);is_discovery='discovery.json' in docs
    numeric=docs['roots.json' if is_discovery else 'declarations.json'][1]
    declarations._fields(numeric,{'format','schema','kind','execution_evidence','image','roots'},'static atlas declaration')
    if (numeric['format'] not in (declarations.FORMAT,boot_sources.FORMAT) or type(numeric['schema']) is not int
            or numeric['schema']!=1 or numeric['kind']!='declared' or numeric['execution_evidence'] is not False):raise ValueError('Unsupported static atlas declaration contract')
    image=numeric['image'];header=0
    if numeric['format']==declarations.FORMAT:
        declarations._fields(image,{'sha256','profile','header','encoding'},'static image')
        if image['header'] not in cartridge.HEADERS or image['encoding'] not in cartridge.ENCODINGS:raise ValueError('Unsupported static source transformation')
        header=512 if image['header']=='copier512' else 0
        size=source['size_bytes']-header;cartridge.bank_map(size,image['profile'])
        declarations._fields(source_metadata,{'image_sha256','decoded_rom_sha256','profile','header','encoding','file_bytes','rom_bytes'},'static source metadata')
        atlas._digest(source_metadata['decoded_rom_sha256'])
        expected={name:image[name] for name in ('profile','header','encoding')}
        expected.update(image_sha256=source['sha256'],decoded_rom_sha256=source_metadata['decoded_rom_sha256'],file_bytes=source['size_bytes'],rom_bytes=size)
    else:expected=boot_sources.metadata(image,source['size_bytes'])
    if image['sha256']!=source['sha256'] or source_metadata!=expected:raise ValueError('Static declaration source binding differs')
    roots=numeric['roots']
    if type(roots) is not list or not 1<=len(roots)<=declarations.MAX_ROOTS:raise ValueError('Static root count exceeds bound')
    if type(provided) is not list or len(provided)!=len(roots):raise ValueError('Static witness count differs from original roots')
    # Root order is canonicalized explicitly; selectors and raw offsets remain
    # distinct even when two banks happen to contain identical instruction bytes.
    roots=sorted(roots,key=lambda row:(row['mpr'],row['pc'],row['selector'],row.get('rom_offsets',row.get('source_offsets',[]))))
    witnesses=[];intervals=set();seen=set()
    for root,witness in zip(roots,provided):
        offset_field='rom_offsets' if numeric['format']==declarations.FORMAT else 'source_offsets'
        declarations._fields(root,{'pc','mpr','selector',offset_field},'static root')
        atlas._fields(witness,{'pc','mpr','selector','data','physical','source_offsets','raw_data'},'static instruction witness')
        pc=integer(root['pc'],65535,'static logical PC');mpr=root['mpr']
        if type(mpr) is not list or len(mpr)!=8:raise ValueError('Static root requires all eight MPRs')
        for byte in mpr:integer(byte,255,'static MPR')
        selector=integer(root['selector'],15 if numeric['format']==declarations.FORMAT and image['profile']=='sf2' else 0,'static selector')
        offsets=root[offset_field]
        if type(offsets) is not list or not 1<=len(offsets)<=7:raise ValueError('Invalid static original offsets')
        for offset in offsets:integer(offset,source['size_bytes']-header-1,'static source offset')
        key=(tuple(mpr),pc,selector,tuple(offsets))
        if key in seen:raise ValueError('Duplicate static root witness')
        seen.add(key)
        data=witness['data']
        if type(data) is not list or len(data)!=len(offsets):raise ValueError('Static instruction witness length differs')
        for byte in data:integer(byte,255,'static instruction byte')
        try:instruction=decode(lambda address:data[(address-pc)&65535],pc,mpr)
        except (ValueError,IndexError) as error:raise ValueError('Invalid static instruction bytes') from error
        if list(instruction.data)!=data:raise ValueError('Static instruction decoding length differs')
        physicals=[physical((pc+i)&65535,mpr) for i in range(len(data))]
        if numeric['format']==declarations.FORMAT:
            banks=cartridge.bank_map(size,image['profile'],selector);derived=[]
            for address in physicals:
                bank=address>>13
                if bank>=128 or banks[bank] is None:raise ValueError('Static instruction is not driven cartridge ROM')
                derived.append(banks[bank]*8192+(address&8191))
            if offsets!=derived:raise ValueError('Static original offsets disagree with loader mapping')
            raw_offsets=[offset+header for offset in offsets]
            raw_data=[_REVERSE[byte] for byte in data] if image['encoding']=='bit-reversed' else list(data)
        else:
            derived=[boot_sources.source_offset(address,source_metadata) for address in physicals]
            if offsets!=derived:raise ValueError('Static boot offsets disagree with loader mapping')
            raw_offsets=list(offsets);raw_data=list(data)
        expected_witness=dict(pc=pc,mpr=mpr,selector=selector,data=list(data),physical=physicals,
                              source_offsets=raw_offsets,raw_data=raw_data)
        if witness!=expected_witness:raise ValueError('Static witness differs from numeric roots/source encoding')
        witnesses.append(expected_witness)
        ordered=sorted(set(raw_offsets));start=end=ordered[0]
        for offset in ordered[1:]:
            if offset==end+1:end=offset
            else:intervals.add((start,end+1));start=end=offset
        intervals.add((start,end+1))
    merged=[]
    for start,end in sorted(intervals):
        if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    ranges=[dict(start=start,length=end-start,nature=['code-static'],
        evidence=['discovery-candidate' if is_discovery else 'declared-static'],counts={}) for start,end in merged]
    value=atlas._base(deepcopy(source));value['producer']=deepcopy(producer);value['ranges']=ranges
    inputs={}
    for row in documents:
        doc=docs[row['name']][1]
        metadata=dict(format=doc['format'],schema=doc['schema'])
        item=dict(kind='static-numeric',sha256=row['sha256'],size_bytes=row['size_bytes'],metadata=metadata)
        if row['sha256'] in inputs and inputs[row['sha256']]!=item:raise ValueError('Static numeric input metadata conflicts')
        inputs[row['sha256']]=item
    value['inputs']=[inputs[digest] for digest in sorted(inputs)]
    if is_discovery:
        report=docs['discovery.json'][1]
        if report.get('source')!=source_metadata or report.get('execution_evidence') is not False or report.get('kind')!='static_candidates':raise ValueError('Static discovery source/evidence differs')
        for name in ('roots.json','seed-roots.json'):
            raw=docs[name][0]
            if report.get('artifacts',{}).get(name)!=dict(sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw)):raise ValueError('Static discovery original graph SHA256 differs')
        policy=dict(analysis_policy=report['analysis_policy'],static_reachability=report['static_reachability'],routine_closure=report['routine_closure'])
    else:policy=dict(static_reachability='not_inferred',routine_closure=False)
    value['extensions']['static']=dict(format=FORMAT,schema=1,kind='static_candidates' if is_discovery else 'declared',
        source_metadata=deepcopy(source_metadata),documents=deepcopy(documents),identities=witnesses,policy=policy,
        mapping='official declaration/discovery loader; raw file offsets include the explicit copier header and byte encoding',
        scope='Unexecuted source-qualified instruction witnesses. No hit counts, execution origin, native qualification or routine-closure claim.')
    return value


def _validate_extension(value):
    extension=value['extensions']['static']
    atlas._fields(extension,{'format','schema','kind','source_metadata','documents','identities','policy','mapping','scope'},'static extension')
    if extension['format']!=FORMAT or type(extension['schema']) is not int or extension['schema']!=1:raise ValueError('Unsupported static atlas format')
    if value['producer']['name']!='pcenginerecomp-static-coverage':raise ValueError('Static atlas producer differs')
    expected=_derive(value['source'],value['producer'],extension['documents'],extension['identities'],extension['source_metadata'])
    if atlas.canonical_bytes(expected)!=atlas.canonical_bytes(value):raise ValueError('Static atlas differs from original numeric witnesses')


def _validate_source(value,source_path):
    """Replay the official source/discovery loader from retained numeric bytes."""
    extension=value['extensions']['static'];documents=_documents(extension['documents'])
    with tempfile.TemporaryDirectory(prefix='pce-static-atlas-') as folder:
        root=Path(folder)
        for name,(raw,_) in documents.items():(root/name).write_bytes(raw)
        if extension['kind']=='static_candidates':
            from .discovery import load_discovery
            discovery=load_discovery(root,source_path);admitted=discovery.declarations
        else:discovery=None;admitted=declarations.load_declarations(root/'declarations.json',source_path)
        if admitted.source_metadata!=extension['source_metadata']:raise ValueError('Static source admission metadata differs')
        actual=_witnesses(admitted,source_path)
        if actual!=extension['identities']:raise ValueError('Static witness bytes differ from admitted source')
        admitted.revalidate()
        if discovery is not None:discovery.revalidate()


def _witnesses(admitted,source_path):
    source=admitted.source_metadata;rom=admitted.format==declarations.FORMAT
    result=[]
    with Path(source_path).open('rb') as stream:
        for root in admitted.roots:
            offsets=[offset+(512 if source['header']=='copier512' else 0) for offset in root['rom_offsets']] if rom else root['source_offsets']
            raw=[]
            for offset in offsets:
                stream.seek(offset);byte=stream.read(1)
                if len(byte)!=1:raise ValueError('Static source shortened during witness read')
                raw.append(byte[0])
            data=[_REVERSE[byte] for byte in raw] if rom and source['encoding']=='bit-reversed' else list(raw)
            result.append(dict(pc=root['pc'],mpr=list(root['mpr']),selector=root['selector'],data=data,
                physical=[physical((root['pc']+i)&65535,root['mpr']) for i in range(len(data))],
                source_offsets=offsets,raw_data=raw))
    return sorted(result,key=lambda row:(row['mpr'],row['pc'],row['selector'],row['source_offsets']))


def export_static_atlas(source_path,*,declarations_path=None,discovery_path=None):
    if (declarations_path is None)==(discovery_path is None):raise ValueError('Choose exactly one static declaration or discovery input')
    discovery=None;documents=[]
    if declarations_path is not None:
        pin=atlas._BoundFile(declarations_path,declarations.MAX_DECLARATION_BYTES)
        raw=Path(declarations_path).read_bytes();document=atlas._json(raw)
        if type(document) is not dict or document.get('format') not in (declarations.FORMAT,boot_sources.FORMAT):
            raise ValueError('Static atlas currently supports one HuCard or boot source; source sets, overlays and CD-sector coordinates require separate adapters')
        admitted=declarations.load_declarations(declarations_path,source_path)
        rows=[('declarations.json',Path(declarations_path))]
    else:
        from .discovery import load_discovery,REPORT_NAME,ROOTS_NAME,SEEDS_NAME
        discovery=load_discovery(discovery_path,source_path);admitted=discovery.declarations
        rows=[(name,discovery.report_path.parent/name) for name in (REPORT_NAME,ROOTS_NAME,SEEDS_NAME)]
        pin=None
    source,store=atlas._source(source_path)
    for name,path in sorted(rows):
        raw=path.read_bytes();documents.append(dict(name=name,sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw),raw_base64=base64.b64encode(raw).decode('ascii')))
    value=_derive(source,_producer(),documents,_witnesses(admitted,source_path),admitted.source_metadata)
    admitted.revalidate()
    if discovery is not None:discovery.revalidate()
    if pin is not None:pin.revalidate()
    store.revalidate();return atlas.validate_atlas(value,source_path)


def validate_static_atlas(value,source_path=None):
    value=atlas.validate_atlas(value,source_path)
    if 'static' not in value['extensions']:raise ValueError('Atlas has no static extension')
    return value
