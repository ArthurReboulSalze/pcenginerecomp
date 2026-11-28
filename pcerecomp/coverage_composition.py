"""Deterministic advisory atlas composition with retained original evidence.

Composition is not an observation-history selector or a native-code input.
Original staged policies/counts remain in their independent canonical layers.
"""
from copy import deepcopy
import hashlib

from . import coverage_atlas as atlas
from .capture import U64

FORMAT='pce-coverage-composition-1'
MAX_LAYERS=32
COUNT_POLICY='union of distinct original-input/full-PC-MPR-byte contributions; report-only, not a history selection policy or fresh work'
RANGE_COUNT_POLICY='counts stay in original layers; top ranges never sum overlapping producer counts'


def _sha(value):return hashlib.sha256(atlas.canonical_bytes(value)).hexdigest()


def _merge_metadata(left,right):
    result=deepcopy(left)
    for name,value in right.items():
        if name not in result:result[name]=deepcopy(value)
        elif type(result[name]) is dict and type(value) is dict:result[name]=_merge_metadata(result[name],value)
        elif atlas.canonical_bytes(result[name])!=atlas.canonical_bytes(value):
            raise ValueError('Composition input metadata conflicts on '+name)
    return result


def _key(row):return tuple(row['mpr']),row['pc'],tuple(row['data'])


def _producer():
    from .project import source_identity
    from pathlib import Path
    identity=source_identity(Path(__file__).resolve().parent.parent)
    return dict(name='pcenginerecomp-coverage-composition',revision=identity['revision'],source_sha256=identity['source_sha256'])


def _derive(documents,producer):
    if type(documents) not in (list,tuple) or not 1<=len(documents)<=MAX_LAYERS:
        raise ValueError('Composition requires one to 32 original atlas layers')
    layers={};original_bytes=0
    for document in documents:
        if type(document) is dict and type(document.get('extensions')) is dict and 'composition' in document['extensions']:
            raise ValueError('Nested composed atlas layers are unsupported; supply original layers')
        raw=atlas.canonical_bytes(document);digest=hashlib.sha256(raw).hexdigest()
        if digest not in layers:
            original_bytes+=len(raw)
            # Every original is embedded in the final atlas. No result can
            # fit if these bytes alone exceed its complete transport bound.
            # Refuse before traversing/merging an impossible aggregate graph.
            if original_bytes>atlas.MAX_ATLAS_BYTES:raise ValueError('Composition aggregate original layer bytes exceed atlas bound')
        document=atlas.validate_atlas(document)
        layers[digest]=document
    ordered=sorted(layers.items());source=ordered[0][1]['source']
    if any(document['source']!=source for _,document in ordered):raise ValueError('Composition source SHA256/size/coordinates differ')
    result=atlas._base(deepcopy(source));result['producer']=deepcopy(producer)
    inputs={};identities={};views={};offsets={};evidence={};events={}
    for digest,document in ordered:
        for item in document['inputs']:
            sha=item['sha256']
            if sha not in inputs:inputs[sha]=deepcopy(item)
            else:
                previous=inputs[sha]
                if any(previous[name]!=item[name] for name in ('kind','size_bytes')):raise ValueError('Composition original input kind/size conflicts')
                previous['metadata']=_merge_metadata(previous['metadata'],item['metadata'])
        for index,span in enumerate(document['ranges']):
            reference=(digest,index)
            events.setdefault(span['start'],[]).append((True,reference))
            events.setdefault(span['start']+span['length'],[]).append((False,reference))
        for index,item in enumerate(document['identities']):
            key=_key(item)
            if key not in identities and len(identities)>=atlas.MAX_IDENTITIES:
                raise ValueError('Composition identity union exceeds atlas bound')
            views.setdefault(key,[]).append(dict(layer_sha256=digest,identity_index=index))
            offsets.setdefault(key,[]).append(item['source_offsets']);evidence.setdefault(key,set()).update(item['evidence'])
            previous=identities.setdefault(key,dict(pc=item['pc'],mpr=deepcopy(item['mpr']),data=deepcopy(item['data']),physical=deepcopy(item['physical']),contributions={}))
            if previous['physical']!=item['physical']:raise ValueError('Composition physical identity witnesses conflict')
            for contribution in item['contributions']:
                sha=contribution['input_sha256'];old=previous['contributions'].get(sha)
                if old is not None and old!=contribution:raise ValueError('Composition same-input identity counts conflict')
                previous['contributions'][sha]=deepcopy(contribution)
    result['inputs']=[inputs[sha] for sha in sorted(inputs)]
    identity_layers=[]
    for key,item in sorted(identities.items()):
        mappings=offsets[key];known=[value for value in mappings if value is not None]
        if known and any(value!=known[0] for value in known):raise ValueError('Composition identity source offsets conflict')
        mapping=None if len(known)!=len(mappings) else deepcopy(known[0])
        contributions=[item['contributions'][sha] for sha in sorted(item['contributions'])]
        native=sum(row['native_hits'] for row in contributions);interpreted=sum(row['interpreted_hits'] for row in contributions)
        if native+interpreted>U64:raise ValueError('Composition identity historical counts overflow')
        item.update(source_offsets=mapping,contributions=contributions,input_sha256s=[row['input_sha256'] for row in contributions],
                    native_hits=native,interpreted_hits=interpreted,evidence=sorted(evidence[key]))
        result['identities'].append(item)
        identity_layers.append(dict(pc=item['pc'],mpr=deepcopy(item['mpr']),data=deepcopy(item['data']),layers=views[key],
            projection='partial-projection-unmapped' if known and mapping is None else 'all-unmapped' if not known else 'all-agree'))
    active=set();previous=None;range_layers=[]
    for position,changes in sorted(events.items()):
        if previous is not None and previous<position and active:
            nature=set();labels=set();references=[]
            for digest,index in sorted(active):
                span=layers[digest]['ranges'][index];nature.update(span['nature']);labels.update(span['evidence'])
                references.append(dict(layer_sha256=digest,range_index=index))
            result['ranges'].append(dict(start=previous,length=position-previous,nature=sorted(nature),evidence=sorted(labels),counts={}))
            range_layers.append(dict(start=previous,length=position-previous,contributors=references))
            if len(result['ranges'])>atlas.MAX_RANGES:raise ValueError('Composition range count exceeds atlas bound')
        for adding,reference in changes:
            if adding:active.add(reference)
            else:active.remove(reference)
        previous=position
    result['extensions']['composition']=dict(format=FORMAT,schema=1,
        layers=[dict(sha256=digest,document=document) for digest,document in ordered],
        count_policy=COUNT_POLICY,range_count_policy=RANGE_COUNT_POLICY,
        range_layers=range_layers,identity_layers=identity_layers,
        source_offset_policy='all layers must supply agreeing offsets; partial projections stay per-layer; conflicting non-null mappings refuse',
        authority='advisory only; original layer history selection policies are unchanged; no native emission or fresh execution authority')
    return result


def compose_atlases(values,*,source_path=None):
    """Compose independent original layers; duplicate canonical layers count once."""
    result=_derive(values,_producer())
    return atlas.validate_atlas(result,source_path)


def _validate_extension(value):
    extension=value['extensions']['composition']
    required={'format','schema','layers','count_policy','range_count_policy','range_layers','identity_layers','source_offset_policy','authority'}
    atlas._fields(extension,required,'composition')
    if extension['format']!=FORMAT or type(extension['schema']) is not int or extension['schema']!=1:raise ValueError('Unsupported atlas composition contract')
    layers=extension['layers']
    if type(layers) is not list or not 1<=len(layers)<=MAX_LAYERS:raise ValueError('Composition layer count exceeds bound')
    documents=[];digests=[]
    for layer in layers:
        atlas._fields(layer,{'sha256','document'},'composition layer');atlas._digest(layer['sha256'])
        document=layer['document']
        if type(document) is not dict or type(document.get('extensions')) is not dict:raise ValueError('Invalid composition layer atlas')
        if 'composition' in document['extensions']:raise ValueError('Nested composed atlas layers are unsupported')
        if _sha(document)!=layer['sha256']:raise ValueError('Composition original layer SHA256 mismatch')
        digests.append(layer['sha256']);documents.append(document)
    if digests!=sorted(set(digests)):raise ValueError('Composition layers require canonical distinct SHA256 order')
    if value['producer']['name']!='pcenginerecomp-coverage-composition':raise ValueError('Composition producer contract differs')
    # A producer pin is historical metadata, not a requirement to import an
    # older SDK. Recompute every derivation with the supplied historical pin.
    expected=_derive(documents,value['producer'])
    if atlas.canonical_bytes(expected)!=atlas.canonical_bytes(value):raise ValueError('Composition facts differ from retained original layers')


def validate_composition(value,source_path=None):
    value=atlas.validate_atlas(value,source_path)
    if 'composition' not in value['extensions']:raise ValueError('Atlas is not a composition')
    return value
