"""Strict source-bound external frame evidence and first-desynchronization reports.

Inspired by r043v/deepeel's named-block DSY1 and failure ring. This authored
format validates complete raw evidence; declared phase/domain mappings still
need independent qualification. No offsets, ignored ranges or hardware changes.
"""
from __future__ import annotations
import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re

FORMAT = 'pce-frame-evidence-1'
MAX_FRAMES = 1_000_000
MAX_DOMAINS = 16
MAX_BLOCK_BYTES = 64*1024*1024
MAX_LINE_BYTES = 65536
MAX_EVIDENCE_BYTES = 512*1024*1024
MAX_MEMBER_BYTES = 64*1024*1024*1024
MAX_MEMBERS = 64
CHUNK_BYTES = 65536

class EvidenceError(ValueError): pass

def _require(ok,message):
    if not ok:raise EvidenceError(message)

def _integer(value,lo,hi,label):
    _require(type(value) is int and lo<=value<=hi,label+' outside integer bounds')
    return value

def _digest(value,label):
    _require(type(value) is str and re.fullmatch('[0-9a-f]{64}',value) is not None,'Invalid '+label+' SHA256')

def _text(value,label,limit=1024):
    _require(type(value) is str and 0<len(value)<=limit and all(ord(ch)>=32 for ch in value),'Invalid '+label)

def _fields(value,names,label):
    _require(type(value) is dict and set(value)==set(names),'Unexpected '+label+' fields')

def _encoded(value):
    return (json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)+'\n').encode('ascii')

def _decode(raw):
    def pairs(items):
        out={}
        for key,value in items:
            _require(key not in out,'Duplicate JSON field');out[key]=value
        return out
    try:return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(EvidenceError('Nonfinite JSON')))
    except (UnicodeError,json.JSONDecodeError) as error:raise EvidenceError('Malformed JSON evidence') from error

def _ordinary(path):
    path=Path(os.path.abspath(path))
    for part in (path,*path.parents):
        _require(not part.is_symlink(),'Evidence links are unsupported')
        if part.exists():_require(not getattr(part.stat(),'st_file_attributes',0)&0x400,'Evidence reparse points are unsupported')
    return path

def _signature(stat):return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_nlink

def _file(path,size=None,maximum=MAX_BLOCK_BYTES):
    path=_ordinary(path);stat=path.stat()
    _require(path.is_file() and stat.st_nlink==1 and stat.st_size<=maximum,'Evidence requires bounded ordinary single-link files')
    if size is not None:_require(stat.st_size==size,'Raw block byte count differs')
    return path,stat

def _relative(root,name):
    _require(type(name) is str and len(name)<=256 and re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*',name) is not None
             and all(part not in ('.','..') for part in name.split('/')),'Invalid relative raw-block member')
    path=_ordinary(root/name)
    _require(path.is_relative_to(root),'Raw block escaped evidence directory')
    return path

def validate_manifest(value):
    _fields(value,{'kind','format','schema','identity','profile','phase','domains','first_frame','frame_count'},'manifest')
    _require(value['kind']=='manifest' and value['format']==FORMAT and type(value['schema']) is int and value['schema']==1,'Unsupported frame evidence format')
    _fields(value['identity'],{'source_sha256','movie_sha256','recording_sha256'},'identity')
    for name,digest in value['identity'].items():_digest(digest,name)
    _fields(value['profile'],{'id','description','core_sha256','settings_sha256'},'profile')
    for name in ('id','description'):_text(value['profile'][name],'profile '+name)
    for name in ('core_sha256','settings_sha256'):_digest(value['profile'][name],name)
    _fields(value['phase'],{'id','description','qualification_sha256'},'phase')
    for name in ('id','description'):_text(value['phase'][name],'phase '+name)
    _digest(value['phase']['qualification_sha256'],'phase qualification')
    _integer(value['first_frame'],0,2**53-1,'first frame');_integer(value['frame_count'],1,MAX_FRAMES,'frame count')
    _require(value['first_frame']+value['frame_count']<=2**53,'Frame span overflows')
    _require(type(value['domains']) is list and 1<=len(value['domains'])<=MAX_DOMAINS,'Invalid domain count')
    names=set()
    for row in value['domains']:
        _fields(row,{'name','bytes','description','origin'},'domain')
        _require(type(row['name']) is str and re.fullmatch('[a-z][a-z0-9_-]{0,31}',row['name']) is not None
                 and row['name'] not in names,'Invalid or duplicate domain name');names.add(row['name'])
        _integer(row['bytes'],1,MAX_BLOCK_BYTES,'domain bytes')
        for name in ('description','origin'):_text(row[name],'domain '+name)
    return value

class _Members:
    def __init__(self,root):self.root=root;self.members={}
    def get(self,block):
        name=block['file']
        if name not in self.members:
            _require(len(self.members)<MAX_MEMBERS,'Too many raw evidence members')
            path,before=_file(_relative(self.root,name),maximum=MAX_MEMBER_BYTES)
            stream=path.open('rb')
            if _signature(before)!=_signature(os.fstat(stream.fileno())):
                stream.close();raise EvidenceError('Raw member changed before open')
            self.members[name]=(path,before,stream)
        path,before,stream=self.members[name]
        _require(block['offset']+block['bytes']<=before.st_size,'Raw range exceeds member extent')
        stream.seek(block['offset'])
        return stream
    def finish(self,rows):
        _require(type(rows) is list and 1<=len(rows)<=MAX_MEMBERS,'Invalid terminal raw-member closure')
        names=[]
        for row in rows:
            _fields(row,{'file','bytes','sha256'},'terminal member')
            _integer(row['bytes'],1,MAX_MEMBER_BYTES,'member bytes');_digest(row['sha256'],'member')
            _relative(self.root,row['file']);names.append(row['file'])
        _require(names==sorted(set(names)) and set(names)==set(self.members),'Missing, duplicate or unexpected terminal member')
        for row in rows:
            path,before,stream=self.members[row['file']]
            _require(row['bytes']==before.st_size,'Terminal raw-member extent differs')
            stream.seek(0);total=0;digest=hashlib.sha256()
            while total<before.st_size:
                raw=stream.read(min(CHUNK_BYTES,before.st_size-total))
                _require(raw,'Truncated terminal raw member');total+=len(raw);digest.update(raw)
            _require(stream.read(1)==b'' and _signature(before)==_signature(path.stat())
                and _signature(before)==_signature(os.fstat(stream.fileno())),
                'Raw member changed before operation closure')
            _require(digest.hexdigest()==row['sha256'],'Terminal raw-member SHA256 differs')
    def recheck(self):
        for path,before,stream in self.members.values():
            _require(_signature(before)==_signature(path.stat())
                and _signature(before)==_signature(os.fstat(stream.fileno())),
                'Raw member changed across operation closure')
    def close(self):
        for _,_,stream in self.members.values():stream.close()

class _Reader:
    def __init__(self,path):
        self.path,self.before=_file(path,maximum=MAX_EVIDENCE_BYTES)
        self.stream=self.path.open('rb');self.members=_Members(self.path.parent);self.total=0;self.body=hashlib.sha256();self.whole=hashlib.sha256()
        try:self.manifest=validate_manifest(self.line());self.index=0
        except BaseException:self.close();raise
    def close(self):self.stream.close();self.members.close()
    def line(self,*,body=True):
        raw=self.stream.readline(min(MAX_LINE_BYTES+1,self.before.st_size-self.total+1));self.total+=len(raw)
        _require(self.total<=self.before.st_size,'Frame evidence grew beyond initial byte extent')
        _require(raw and len(raw)<=MAX_LINE_BYTES and raw.endswith(b'\n'),'Truncated or oversized frame evidence line')
        value=_decode(raw);_require(_encoded(value)==raw,'Noncanonical frame evidence line')
        self.whole.update(raw)
        if body:self.body.update(raw)
        return value
    def frame(self):
        value=self.line();_fields(value,{'kind','frame','blocks'},'frame')
        _require(value['kind']=='frame' and type(value['frame']) is int
                 and value['frame']==self.manifest['first_frame']+self.index,'Missing or nonmonotonic frame')
        domains=self.manifest['domains'];blocks=value['blocks']
        _require(type(blocks) is list and len(blocks)==len(domains),'Missing or duplicate frame blocks')
        for block,domain in zip(blocks,domains):
            _fields(block,{'name','file','offset','bytes','sha256'},'raw block')
            _require(block['name']==domain['name'],'Missing, duplicate or reordered frame block')
            _integer(block['offset'],0,MAX_MEMBER_BYTES,'raw block offset')
            _integer(block['bytes'],1,MAX_BLOCK_BYTES,'raw block bytes');_digest(block['sha256'],'raw block')
            _require(block['bytes']==domain['bytes'],'Raw domain size differs')
            _relative(self.path.parent,block['file'])
        self.index+=1
        return value
    def finish(self):
        value=self.line(body=False);_fields(value,{'kind','frames','first_frame','last_frame','records_sha256','members'},'complete footer')
        _require(value['kind']=='complete' and type(value['frames']) is int and value['frames']==self.index==self.manifest['frame_count']
            and type(value['first_frame']) is int and value['first_frame']==self.manifest['first_frame']
            and type(value['last_frame']) is int and value['last_frame']==value['first_frame']+self.index-1,'Incomplete frame span/footer')
        _digest(value['records_sha256'],'records')
        _require(value['records_sha256']==self.body.hexdigest(),'Frame records SHA256 differs')
        _require(self.stream.read(1)==b'' and self.total==self.before.st_size,'Trailing frame evidence or unequal EOF')
        _require(_signature(self.before)==_signature(self.path.stat()),'Frame evidence changed during comparison')
        self.members.finish(value['members'])
        return dict(sha256=self.whole.hexdigest(),bytes=self.total,members=value['members'])

def _compare_block(a_members,a,b_members,b):
    fa,fb=a_members.get(a),b_members.get(b)
    ha,hb=hashlib.sha256(),hashlib.sha256();total=0;different=0;first=None
    while total<a['bytes']:
        size=min(CHUNK_BYTES,a['bytes']-total);ra,rb=fa.read(size),fb.read(size)
        _require(len(ra)==len(rb)==size,'Truncated raw frame block')
        ha.update(ra);hb.update(rb)
        if ra!=rb:
            for i,(x,y) in enumerate(zip(ra,rb)):
                if x!=y:
                    different+=1
                    if first is None:first=dict(offset=total+i,a=x,b=y)
        total+=size
    _require(ha.hexdigest()==a['sha256'] and hb.hexdigest()==b['sha256'],'Raw block SHA256 differs')
    return different,first


def compare(a,b,*,history=8,sustained_frames=20,sustained_bytes=1):
    """Compare complete declared evidence; no phase shifts or ignored bytes."""
    _integer(history,0,256,'history frames');_integer(sustained_frames,1,MAX_FRAMES,'sustained frames')
    _integer(sustained_bytes,1,MAX_BLOCK_BYTES*MAX_DOMAINS,'sustained bytes')
    left=right=None
    try:
        left=_Reader(a);right=_Reader(b);ma,mb=left.manifest,right.manifest
        _require(ma['identity']==mb['identity'],'Source/movie/recording identity mismatch')
        _require(ma['phase']==mb['phase'],'Unqualified or mismatched comparison phase')
        _require((ma['first_frame'],ma['frame_count'])==(mb['first_frame'],mb['frame_count']),'Expected frame spans differ')
        _require([{k:r[k] for k in ('name','bytes','description')} for r in ma['domains']]==
                 [{k:r[k] for k in ('name','bytes','description')} for r in mb['domains']],'Qualified domain descriptions differ')
        ring=deque(maxlen=history);first=None;context=[];ranges=[];run_start=None;frames_different=0;bytes_different=0
        for _ in range(ma['frame_count']):
            fa,fb=left.frame(),right.frame();differences=0;digests=[]
            for ba,bb in zip(fa['blocks'],fb['blocks']):
                count,point=_compare_block(left.members,ba,right.members,bb);differences+=count
                digests.append(dict(name=ba['name'],a_sha256=ba['sha256'],b_sha256=bb['sha256'],different_bytes=count))
                if point is not None and first is None:
                    first=dict(frame=fa['frame'],block=ba['name'],**point);context=list(ring)
            frame=fa['frame'];frames_different+=bool(differences);bytes_different+=differences
            if differences>=sustained_bytes:
                if run_start is None:run_start=frame
            elif run_start is not None:
                if frame-run_start>=sustained_frames:ranges.append(dict(first_frame=run_start,last_frame=frame-1,frames=frame-run_start))
                run_start=None
            ring.append(dict(frame=frame,blocks=digests))
        if run_start is not None:
            end=ma['first_frame']+ma['frame_count']
            if end-run_start>=sustained_frames:ranges.append(dict(first_frame=run_start,last_frame=end-1,frames=end-run_start))
        pins=dict(a=left.finish(),b=right.finish())
        left.members.recheck();right.members.recheck()
        _require(_signature(left.before)==_signature(left.path.stat())
            and _signature(right.before)==_signature(right.path.stat()),'Frame evidence changed across operation closure')
        return dict(format='pce-frame-comparison-1',schema=1,passed=first is None,frames=ma['frame_count'],
            first_difference=first,preceding_frames=context,sustained_ranges=ranges,
            differing_frames=frames_different,differing_bytes=bytes_different,evidence=pins,
            identity=ma['identity'],phase=ma['phase'],profiles=dict(a=ma['profile'],b=mb['profile']),
            domain_origins=dict(a=ma['domains'],b=mb['domains']),
            phase_qualification='Caller-declared evidence SHA256, not an authenticated certificate',
            scope='Complete raw blocks under declared phase/domain mappings; no producer-authenticity, hardware, native or game-progress claim')
    finally:
        if left:left.close()
        if right:right.close()

def write_evidence(directory,manifest,frames):
    """Exclusively write caller-observed frames; partial failures remain partial.

    frames yields {'frame': integer, 'blocks': {domain_name: exact bytes}}.
    Raw blocks append to one payload; footer pins its whole extent and SHA256.
    A producer is a trust boundary: this writer does not authenticate a core.
    """
    manifest=_decode(_encoded(validate_manifest(manifest)));directory=_ordinary(directory)
    _require(not directory.exists(),'Evidence directory already exists');directory.mkdir();(directory/'raw').mkdir()
    path=directory/'frames.jsonl';digest=hashlib.sha256();total=0;count=0
    member_digest=hashlib.sha256();member_bytes=0
    with path.open('xb') as stream,(directory/'raw/payload.bin').open('xb') as payload:
        def emit(value,*,body=True):
            nonlocal total
            raw=_encoded(value);total+=len(raw)
            _require(len(raw)<=MAX_LINE_BYTES and total<=MAX_EVIDENCE_BYTES,'Frame evidence byte bound exceeded')
            stream.write(raw)
            if body:digest.update(raw)
        emit(manifest)
        for row in frames:
            _require(count<manifest['frame_count'],'Too many producer frames')
            _fields(row,{'frame','blocks'},'producer frame')
            _require(type(row['frame']) is int and row['frame']==manifest['first_frame']+count,'Producer frame span differs')
            _require(type(row['blocks']) is dict and set(row['blocks'])=={d['name'] for d in manifest['domains']},'Producer blocks differ')
            blocks=[]
            for d in manifest['domains']:
                raw=row['blocks'][d['name']];_require(type(raw) is bytes and len(raw)==d['bytes'],'Producer raw bytes differ')
                relative='raw/payload.bin'
                _require(member_bytes+len(raw)<=MAX_MEMBER_BYTES,'Raw payload byte bound exceeded')
                payload.write(raw);member_digest.update(raw)
                blocks.append(dict(name=d['name'],file=relative,offset=member_bytes,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
                member_bytes+=len(raw)
            emit(dict(kind='frame',frame=row['frame'],blocks=blocks));count+=1
        _require(count==manifest['frame_count'],'Producer ended before expected frame span')
        payload.flush();os.fsync(payload.fileno())
        emit(dict(kind='complete',members=[dict(file='raw/payload.bin',bytes=member_bytes,sha256=member_digest.hexdigest())],frames=count,first_frame=manifest['first_frame'],last_frame=manifest['first_frame']+count-1,
                  records_sha256=digest.hexdigest()),body=False)
        stream.flush();os.fsync(stream.fileno())
    return path

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('a',type=Path);p.add_argument('b',type=Path)
    p.add_argument('--history',type=int,default=8);p.add_argument('--sustained-frames',type=int,default=20)
    p.add_argument('--sustained-bytes',type=int,default=1);p.add_argument('--output',type=Path)
    args=p.parse_args(argv)
    try:
        result=compare(args.a,args.b,history=args.history,sustained_frames=args.sustained_frames,sustained_bytes=args.sustained_bytes)
        code=0 if result['passed'] else 1
    except (EvidenceError,OSError) as error:result=dict(passed=False,error=str(error),evidence_complete=False);code=2
    raw=_encoded(result)
    if args.output:
        with args.output.open('xb') as stream:stream.write(raw)
    else:print(raw.decode('ascii'),end='')
    return code

if __name__=='__main__':raise SystemExit(main())
