"""Bounded offline PNG envelopes and advisory deepeel coverage import.

Format interpretation references r043v/deepeel (MIT), commit
a9050514293c2e82f5f89faf8fc9d61745f1fdce, src/report/map.c and coverage.h.
This implementation is authored here. It does not execute foreign states/code
or promote foreign classifications/counts to authenticated captures.
"""
import base64
import hashlib
from pathlib import Path
import struct
import zlib

from . import coverage_atlas as atlas

MAGIC=b'\x89PNG\r\n\x1a\n'
KEY='pce_coverage_atlas'
COMPAT_KEY='pce_coverage_compat'
MAX_PNG_BYTES=128*1024*1024
MAX_METADATA_BYTES=64*1024*1024
MAX_CHUNK_BYTES=64*1024*1024
MAX_CHUNKS=65536
MAX_PIXELS=64*1024*1024
MAX_RETAINED_PAYLOAD_BYTES=4*1024*1024
MAX_LEGACY_FRAME_BYTES=64*1024*1024
REFERENCE_PIN='a9050514293c2e82f5f89faf8fc9d61745f1fdce'
CLASSES=('unknown','code-natural','code-forced','code-static','data-copied',
    'data-read','data-static','table','padding','inferred-data','inferred-code',
    'inferred-padding','probable-code','probable-data','data-music','data-sample',
    'data-palette','data-vram')
SOURCES=('session','fork-natural','fork-forced','static-closure','provenance',
    'static-scan','copy','sibling','solved','probe','index-replay','rng','signature',
    'seed-ram','irq','bank-fork')


def _inflate(raw,maximum):
    inflater=zlib.decompressobj()
    try:
        result=inflater.decompress(raw,maximum+1)
        if len(result)>maximum or inflater.unconsumed_tail:raise ValueError('PNG metadata exceeds decompression bound')
        if not inflater.eof or inflater.unused_data:raise ValueError('PNG metadata requires one complete zlib stream')
        return result
    except zlib.error as error:raise ValueError('Invalid compressed PNG metadata') from error


def _chunk(kind,raw):
    return struct.pack('>I',len(raw))+kind+raw+struct.pack('>I',zlib.crc32(kind+raw)&0xffffffff)


def _text(key,raw):
    return _chunk(b'zTXt',key.encode('latin-1')+b'\x00\x00'+zlib.compress(raw,9))


def _read_png(path):
    store=atlas._BoundFile(path,MAX_PNG_BYTES);pin=store.snapshot
    metadata={};remaining=MAX_METADATA_BYTES;seen_header=False;seen_image=False;ended=False;count=0
    with Path(path).open('rb') as stream:
        if stream.read(8)!=MAGIC:raise ValueError('Invalid PNG signature')
        while not ended:
            header=stream.read(8)
            if len(header)!=8:raise ValueError('Truncated PNG chunk header')
            length,kind=struct.unpack('>I4s',header);count+=1
            if count>MAX_CHUNKS or length>MAX_CHUNK_BYTES:raise ValueError('PNG chunk bound exceeded')
            if not all(65<=c<=90 or 97<=c<=122 for c in kind):raise ValueError('Invalid PNG chunk type')
            raw=stream.read(length);crc=stream.read(4)
            if len(raw)!=length or len(crc)!=4:raise ValueError('Truncated PNG chunk')
            if struct.unpack('>I',crc)[0]!=(zlib.crc32(kind+raw)&0xffffffff):raise ValueError('PNG chunk CRC mismatch')
            if not seen_header and kind!=b'IHDR':raise ValueError('PNG requires first IHDR')
            if kind==b'IHDR':
                if seen_header or length!=13:raise ValueError('Duplicate or invalid PNG IHDR')
                width,height,depth,color,compression,filters,interlace=struct.unpack('>IIBBBBB',raw)
                valid_depth={0:(1,2,4,8,16),2:(8,16),3:(1,2,4,8),4:(8,16),6:(8,16)}
                if (not width or not height or width*height>MAX_PIXELS or color not in valid_depth or depth not in valid_depth[color]
                        or compression or filters or interlace not in (0,1)):raise ValueError('Unsupported PNG image envelope')
                seen_header=True
            elif kind==b'IDAT':seen_image=True
            elif kind==b'IEND':
                if length or not seen_image:raise ValueError('Invalid PNG IEND/image envelope')
                ended=True
                if stream.read(1):raise ValueError('Trailing PNG bytes')
            elif kind in (b'tEXt',b'zTXt'):
                key,sep,payload=raw.partition(b'\x00')
                if not sep or not 1<=len(key)<=79 or any(c<32 or c==127 for c in key):raise ValueError('Invalid PNG metadata keyword')
                name=key.decode('latin-1')
                if name in metadata:raise ValueError('Duplicate PNG metadata keyword')
                if kind==b'zTXt':
                    if not payload or payload[0]!=0:raise ValueError('Unsupported PNG metadata compression')
                    payload=_inflate(payload[1:],remaining)
                if len(payload)>remaining:raise ValueError('PNG metadata exceeds aggregate bound')
                remaining-=len(payload);metadata[name]=payload
            elif kind==b'iTXt':
                # Do not silently ignore an alternative encoding of a keyword
                # that could otherwise supply a conflicting coverage document.
                raise ValueError('PNG iTXt coverage transport is unsupported')
            elif kind[0]&32==0 and kind!=b'PLTE':raise ValueError('Unknown critical PNG chunk')
    store.revalidate()
    return metadata,dict(sha256=pin.sha256,size_bytes=pin.size_bytes),store


def _cv(raw,frame):
    runs=[];pos=0;offset=0
    while pos<len(raw):
        cls=raw[pos];pos+=1;run=0;shift=0;start=pos
        while True:
            if pos>=len(raw) or shift>63:raise ValueError('Truncated/overflow PNG classification RLE')
            byte=raw[pos];pos+=1;run|=(byte&127)<<shift
            if not byte&128:break
            shift+=7
        if cls>=len(CLASSES) or not run or run>frame-offset:raise ValueError('Invalid PNG classification RLE span')
        # Reject overlong encodings, avoiding multiple byte spellings of one map.
        if pos-start>1 and byte==0:raise ValueError('Noncanonical PNG classification RLE')
        if len(runs)>=atlas.MAX_RANGES:raise ValueError('PNG classification range count exceeded')
        runs.append((offset,run,cls));offset+=run
    if offset!=frame:raise ValueError('PNG classification does not fill source frame')
    return runs


def _payload_lineage(metadata):
    rows=[];retained=0
    for name,raw in sorted(metadata.items()):
        row=dict(keyword=name,sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw))
        if retained+len(raw)<=MAX_RETAINED_PAYLOAD_BYTES:
            row['raw_base64']=base64.b64encode(raw).decode('ascii');retained+=len(raw)
        rows.append(row)
    return rows


def _evidence(bits):
    labels=['external-unverified']
    labels.extend('deepeel-'+name for index,name in enumerate(SOURCES) if bits&(1<<index))
    for index in range(16,32):
        if bits&(1<<index):labels.append('deepeel-source-bit-'+str(index))
    return sorted(labels)


def _channels(raw,frame):
    if len(raw)<28 or raw[:4]!=b'DPCH':raise ValueError('Invalid deepeel DPCH header')
    version,platform,n,bank,mask=struct.unpack_from('<IIQII',raw,4)
    if version!=1 or n!=frame or bank!=0x4000 or mask&~255:raise ValueError('Unsupported deepeel DPCH geometry/version')
    widths=(1,1,1,4,4,4,4,4);offset=28;sections={}
    for bit,width in enumerate(widths):
        if mask&(1<<bit):
            size=n*width
            if size>len(raw)-offset:raise ValueError('Truncated deepeel DPCH array')
            sections[bit]=(offset,width);offset+=size
    if offset!=len(raw):raise ValueError('Trailing deepeel DPCH bytes')
    return dict(version=version,reported_platform=platform,bank_unit=bank,mask=mask),sections


def _first_seen(raw,frame):
    if len(raw)<20 or raw[:4]!=b'DPFI':raise ValueError('Invalid deepeel DPFI header')
    version,count,dropped=struct.unpack_from('<IIQ',raw,4)
    if version!=1 or count>atlas.MAX_RANGES or len(raw)!=20+20*count:raise ValueError('Invalid deepeel DPFI length/version')
    for offset in range(20,len(raw),20):
        key,source,stamp,actor=struct.unpack_from('<IIQI',raw,offset)
        if key>=frame or not source:raise ValueError('Invalid deepeel first-seen byte/source')
    return dict(version=version,entries=count,dropped=dropped)


def _import_legacy(metadata,binding,source_path):
    if 'dpCv' not in metadata:raise ValueError('PNG has no supported coverage atlas or deepeel class vector')
    source,store=atlas._source(source_path);size=source['size_bytes'];frame=((size+0x3fff)//0x4000)*0x4000
    if frame>MAX_LEGACY_FRAME_BYTES:raise ValueError('Deepeel legacy frame exceeds 64 MiB bound; use a canonical source-bound atlas')
    runs=_cv(metadata['dpCv'],frame)
    value=atlas._base(source);value['producer']=dict(name='deepeel-external',revision=None,source_sha256=None)
    extra=dict(reference_repository='https://github.com/r043v/deepeel',reference_commit=REFERENCE_PIN,
        source_binding='Caller-selected source SHA256 and size, not authenticated by the foreign PNG.',
        frame_bytes=frame,source_bytes=size,padding_bytes=frame-size,
        coordinate='physical-file-byte-index; 16KiB transport chunks are not HuC6280 banks',
        payloads=_payload_lineage(metadata),reported_platform_is_not_mapper=True)
    channels={};raw=metadata.get('dpCh',b'')
    if raw:extra['channels'],channels=_channels(raw,frame)
    if 'dpFi' in metadata:extra['first_seen']=_first_seen(metadata['dpFi'],frame)
    if 'deepeel_meta' in metadata:
        try:extra['producer_metadata']=atlas._json(metadata['deepeel_meta'])
        except ValueError:extra['producer_metadata_unparsed']=True
    value['inputs']=[dict(kind='deepeel-png',**binding,metadata=dict(assurance='external-unverified'))]
    def fields(index):
        flags=0;counts={}
        for bit,(offset,width) in channels.items():
            number=int.from_bytes(raw[offset+index*width:offset+(index+1)*width],'little')
            if bit==7:flags=number
            else:counts[('deepeel-exec-flags','deepeel-data-flags','deepeel-static-flags',
                          'deepeel-exec-hits','deepeel-data-hits','deepeel-play-exec-hits',
                          'deepeel-play-data-hits')[bit]]=number
        return _evidence(flags),counts
    for start,length,cls in runs:
        end=min(size,start+length)
        if start>=size:continue
        # Unknown bytes can still have producer-reported read-sweep evidence.
        if not channels:
            if cls:value['ranges'].append(dict(start=start,length=end-start,nature=[CLASSES[cls]],evidence=['external-unverified'],counts={}))
            continue
        cursor=start;current=fields(start)
        for index in range(start+1,end+1):
            next_fields=fields(index) if index<end else None
            if next_fields!=current:
                evidence,counts=current
                if cls or any(counts.values()) or evidence!=['external-unverified']:
                    value['ranges'].append(dict(start=cursor,length=index-cursor,nature=[CLASSES[cls]],evidence=evidence,counts=counts))
                    if len(value['ranges'])>atlas.MAX_RANGES:raise ValueError('PNG expanded range count exceeded')
                cursor=index;current=next_fields
    value['extensions']['deepeel']=extra
    extra['imported_atlas_sha256']=hashlib.sha256(atlas.canonical_bytes(value)).hexdigest()
    store.revalidate();return atlas.validate_atlas(value)


def import_png(path,source_path=None):
    """Load our canonical atlas envelope, or bind an advisory deepeel PNG."""
    metadata,binding,store=_read_png(path)
    if KEY in metadata:
        value=atlas.validate_atlas(atlas._json(metadata[KEY]),source_path)
        if atlas.canonical_bytes(value)!=metadata[KEY]:raise ValueError('PNG atlas metadata requires canonical JSON')
        if 'dpCv' in metadata or COMPAT_KEY in metadata:
            if COMPAT_KEY not in metadata:raise ValueError('Ambiguous PNG coverage representations')
            report=atlas._json(metadata[COMPAT_KEY])
            fields={'format','schema','lossy','preserved_original_channels','preserved_original_classification','omitted_original_keywords',
                    'frame_bytes','source_bytes','padding_bytes','bank_unit','atlas_sha256','losses','members'}
            if (type(report) is not dict or set(report)!=fields
                    or report.get('format')!='pce-coverage-compatibility-1' or type(report['schema']) is not int or report['schema']!=1
                    or report.get('atlas_sha256')!=hashlib.sha256(metadata[KEY]).hexdigest()
                    or type(report.get('members')) is not dict
                    or type(report['lossy']) is not bool or type(report['preserved_original_channels']) is not bool
                    or type(report['preserved_original_classification']) is not bool
                    or type(report['omitted_original_keywords']) is not list or type(report['losses']) is not list
                    or any(type(item) is not str for item in report['omitted_original_keywords']+report['losses'])
                    or report['omitted_original_keywords']!=sorted(set(report['omitted_original_keywords']))
                    or report['lossy']!=(not report['preserved_original_classification'] or bool(report['omitted_original_keywords']))
                    or report['preserved_original_channels']!=(report['preserved_original_classification'] and not report['omitted_original_keywords'])
                    or report['source_bytes']!=value['source']['size_bytes']
                    or report['bank_unit']!=16384
                    or report['frame_bytes']!=((value['source']['size_bytes']+16383)//16384)*16384
                    or report['padding_bytes']!=report['frame_bytes']-report['source_bytes']):raise ValueError('Invalid PNG compatibility binding')
            actual={name:hashlib.sha256(raw).hexdigest() for name,raw in metadata.items() if name not in (KEY,COMPAT_KEY)}
            if actual!=report['members']:raise ValueError('PNG compatibility payload changed')
    else:
        if source_path is None:raise ValueError('Deepeel PNG import requires an explicit source image')
        value=_import_legacy(metadata,binding,source_path)
    store.revalidate();return value


def import_deepeel(path,source_path):
    """Import only the legacy external format; canonical atlas uses import_png."""
    metadata,binding,store=_read_png(path)
    if KEY in metadata:raise ValueError('Use import_png for a canonical atlas envelope')
    value=_import_legacy(metadata,binding,source_path);store.revalidate();return value


def _leb(value):
    result=bytearray()
    while True:
        byte=value&127;value>>=7;result.append(byte|(128 if value else 0))
        if not value:return bytes(result)


def _conservative_cv(value):
    size=value['source']['size_bytes'];frame=((size+16383)//16384)*16384
    if frame>MAX_LEGACY_FRAME_BYTES:raise ValueError('Deepeel compatibility frame exceeds 64 MiB bound')
    runs=[];position=0
    def add(start,end,cls):
        if start==end:return
        if runs and runs[-1][2]==cls:runs[-1]=(runs[-1][0],end-runs[-1][0],cls)
        else:runs.append((start,end-start,cls))
    for span in value['ranges']:
        add(position,span['start'],0);names=span['nature'];cls=0
        # Legacy classes cannot express our confidence/lineage/context graph.
        # Never turn an atlas hint into legacy "naturally executed" code/data.
        if any('code' in name for name in names):cls=10
        elif any('data' in name for name in names):cls=9
        elif 'table' in names:cls=7
        elif any('pad' in name for name in names):cls=11
        add(span['start'],span['start']+span['length'],cls)
        position=span['start']+span['length']
    add(position,frame,0)
    return b''.join(bytes([cls])+_leb(length) for _,length,cls in runs),frame


def _map_text(raw,frame):
    rows=[]
    for start,length,cls in _cv(raw,frame):
        end=start+length
        while start<end:
            bank=start//16384;stop=min(end,(bank+1)*16384);base=16384 if bank else 0
            rows.append(f'{bank} {base+start%16384:x} {base+(stop-1)%16384:x} {CLASSES[cls]}\n')
            start=stop
            if len(rows)>atlas.MAX_RANGES:raise ValueError('Legacy text map range count exceeded')
    return ''.join(rows).encode('ascii')


def _compatibility(value):
    """Preserve unchanged imported channels, or explicitly lower to hint classes."""
    copied=atlas._json(atlas.canonical_bytes(value));extra=copied['extensions'].get('deepeel')
    payloads={};preserved=False;omitted=[]
    if type(extra) is dict:
        fingerprint=extra.pop('imported_atlas_sha256',None)
        if fingerprint==hashlib.sha256(atlas.canonical_bytes(copied)).hexdigest():
            for item in extra.get('payloads',[]):
                if type(item) is not dict or type(item.get('keyword')) is not str:continue
                name=item['keyword']
                if name in (KEY,COMPAT_KEY):continue
                if 'raw_base64' not in item:omitted.append(name);continue
                try:raw=base64.b64decode(item['raw_base64'],validate=True)
                except (ValueError,TypeError) as error:raise ValueError('Invalid retained PNG payload') from error
                if len(raw)!=item.get('size_bytes') or hashlib.sha256(raw).hexdigest()!=item.get('sha256'):raise ValueError('Retained PNG payload SHA256/size mismatch')
                payloads[name]=raw
            preserved='dpCv' in payloads
    size=value['source']['size_bytes'];frame=((size+16383)//16384)*16384
    if frame>MAX_LEGACY_FRAME_BYTES:raise ValueError('Deepeel compatibility frame exceeds 64 MiB bound')
    if preserved:
        _cv(payloads['dpCv'],frame)
        if 'dpCh' in payloads:_channels(payloads['dpCh'],frame)
        if 'dpFi' in payloads:_first_seen(payloads['dpFi'],frame)
        losses=['Existing external provenance remains unverified; 16KiB chunks describe transport, not PCE banks.']
        if omitted:losses.append('Some original metadata payloads exceed the retained raw-payload bound and are omitted; their hashes remain in the full atlas.')
    else:
        payloads={};payloads['dpCv'],frame=_conservative_cv(value)
        losses=['Legacy classification is lossy: code/data/padding are only inferred; logical PC, full MPR, source variants and contribution lineage remain solely in the complete atlas.',
                'Unmapped identities produce no legacy code bytes. No execution/read counters or authentic path claims are manufactured.']
    if 'deepeel_map' not in payloads:payloads['deepeel_map']=_map_text(payloads['dpCv'],frame)
    if 'deepeel_meta' not in payloads:payloads['deepeel_meta']=b'{"producer":"pcenginerecomp","advisory":true}\n'
    report=dict(format='pce-coverage-compatibility-1',schema=1,lossy=not preserved or bool(omitted),
        preserved_original_classification=preserved,
        preserved_original_channels=preserved and not omitted,omitted_original_keywords=sorted(omitted),
        frame_bytes=frame,source_bytes=size,padding_bytes=frame-size,bank_unit=16384,
        atlas_sha256=hashlib.sha256(atlas.canonical_bytes(value)).hexdigest(),losses=losses,
        members={name:hashlib.sha256(raw).hexdigest() for name,raw in sorted(payloads.items())})
    return payloads,report


def export_png(value,out,*,deepeel_compat=False):
    """Write an authored RGB overview and exact atlas metadata, without a GPU."""
    if type(deepeel_compat) is not bool:raise ValueError('PNG compatibility selection requires a boolean')
    value=atlas.validate_atlas(value);payload=atlas.canonical_bytes(value)
    width=256;height=128;pixels=width*height;size=value['source']['size_bytes']
    # Fixed pixel count: each pixel samples its byte bucket. JSON carries the
    # exact ranges; the image is never used to reconstruct those ranges.
    palette=((32,35,42),(71,180,130),(245,178,68),(103,146,211),(193,108,193),(120,124,131))
    rgb=bytearray();ranges=value['ranges'];cursor=0
    for pixel in range(pixels):
        address=min(size-1,pixel*size//pixels)
        while cursor<len(ranges) and ranges[cursor]['start']+ranges[cursor]['length']<=address:cursor+=1
        names=(ranges[cursor]['nature'] if cursor<len(ranges) and ranges[cursor]['start']<=address else ['unknown'])
        color=0
        if any('code' in name for name in names):color=2 if any(name.startswith(('inferred','probable')) for name in names) else 1
        elif any('data' in name for name in names):color=3
        elif 'table' in names:color=4
        elif any('pad' in name for name in names):color=5
        rgb.extend(palette[color])
    scan=b''.join(b'\x00'+rgb[row*width*3:(row+1)*width*3] for row in range(height))
    raw=MAGIC+_chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))
    raw+=_text(KEY,payload)
    if deepeel_compat:
        compatibility,report=_compatibility(value)
        report_payload=atlas.canonical_bytes(report)
        if len(payload)+len(report_payload)+sum(len(data) for data in compatibility.values())>MAX_METADATA_BYTES:
            raise ValueError('PNG compatibility metadata exceeds aggregate bound')
        for name,data in sorted(compatibility.items()):raw+=_text(name,data)
        raw+=_text(COMPAT_KEY,report_payload)
    raw+=_chunk(b'IDAT',zlib.compress(scan,9))+_chunk(b'IEND',b'')
    if len(raw)>MAX_PNG_BYTES:raise ValueError('Atlas PNG exceeds transport byte bound')
    with Path(out).open('xb') as stream:stream.write(raw)
    return value
