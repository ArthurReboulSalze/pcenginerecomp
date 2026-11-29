"""Source-bound input recordings and reproducible input-only replay cohorts.

BK2 conversion admits button timelines, never foreign states or core settings.
The imported ZIP is retained exactly; replay synchronization is not inferred.
"""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
import base64
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import sys
import zipfile

from .capture import integer
from .coverage_atlas import _BoundFile

FORMAT = 'pce-input-recording-1'
MAX_FRAMES = 10_000_000
MAX_RUNS = 1_000_000
MAX_RECORDING_BYTES = 64 * 1024 * 1024
MAX_BK2_BYTES = 16 * 1024 * 1024
MAX_BK2_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_TICK_EVENTS = 65536
MAX_TICK_SCRIPT_BYTES = 4 * 1024 * 1024
COHORTS = ('random', 'recorded_segments', 'random_no_menu')
GENERATOR = 'sha256-counter-input-v1'
MENU_MASK = 0xC
BK2_PROFILE = 'bizhawk-pce-two-button-input-only-v1'
BIZHAWK_PIN = '70449050af581f42e4b8d289dc431f3ac19cc6bc'
_ALLOWED_MEMBERS = {'Header.txt', 'Input Log.txt', 'SyncSettings.json',
                    'Comments.txt', 'Subtitles.txt', 'BizState 1.0', 'BizVersion.txt'}
_BUTTONS = {'B1': 1, 'I': 1, 'B2': 2, 'II': 2, 'Select': 4, 'Run': 8,
            'Up': 16, 'Right': 32, 'Down': 64, 'Left': 128}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _fields(value, expected, label):
    _require(type(value) is dict and set(value) == set(expected), 'Invalid '+label+' fields')


def _digest(value, length=64):
    _require(type(value) is str and re.fullmatch('[0-9a-f]{'+str(length)+'}', value) is not None,
             'Expected lowercase hexadecimal digest')


def canonical_bytes(value):
    try:
        parts = []; total = 0
        encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        for part in encoder.iterencode(value):
            chunk = part.encode('ascii'); total += len(chunk)
            _require(total < MAX_RECORDING_BYTES, 'Recording exceeds 64 MiB')
            parts.append(chunk)
        raw = b''.join(parts)+b'\n'
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError('Invalid recording JSON') from error
    _require(len(raw) <= MAX_RECORDING_BYTES, 'Recording exceeds 64 MiB')
    return raw


def _json(raw):
    def pairs(items):
        result = {}
        for name, value in items:
            _require(name not in result, 'Duplicate JSON field')
            result[name] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise ValueError('Invalid recording JSON') from error


def _source(path):
    pin = _BoundFile(path, 8 * 1024 * 1024 * 1024)
    h = hashlib.sha1(); md5 = hashlib.md5(); sha256 = hashlib.sha256()
    with Path(path).open('rb') as stream:
        remaining = pin.snapshot.size_bytes
        while remaining:
            chunk = stream.read(min(1024*1024, remaining))
            _require(bool(chunk), 'Source changed during hash binding')
            h.update(chunk)
            md5.update(chunk)
            sha256.update(chunk)
            remaining -= len(chunk)
        _require(not stream.read(1), 'Source changed during hash binding')
    _require(sha256.hexdigest() == pin.snapshot.sha256, 'Source changed during hash binding')
    pin.revalidate()
    return dict(sha256=pin.snapshot.sha256, sha1=h.hexdigest(), md5=md5.hexdigest(),
                size_bytes=pin.snapshot.size_bytes, normalization='none'), pin


def _source_fields(value):
    _fields(value, {'sha256', 'sha1', 'md5', 'size_bytes', 'normalization'}, 'input source')
    _digest(value['sha256']); _digest(value['sha1'], 40); _digest(value['md5'], 32)
    integer(value['size_bytes'], 8*1024*1024*1024, 'source bytes', 1)
    _require(value['normalization'] == 'none', 'Input source normalization is unsupported')


def _append(result, frames, masks):
    if not frames:
        return
    masks = list(masks)
    if result and result[-1]['masks'] == masks:
        result[-1]['frames'] += frames
    else:
        _require(len(result) < MAX_RUNS, 'Input run count exceeds bound')
        result.append(dict(frames=frames, masks=masks))


def _runs(rows, *, canonical):
    _require(type(rows) in (list, tuple) and 1 <= len(rows) <= MAX_RUNS,
             'Expected one to one million input runs')
    ports = None; total = 0; result = []
    for row in rows:
        _fields(row, {'frames', 'masks'}, 'input run')
        frames = integer(row['frames'], MAX_FRAMES, 'input run frames', 1)
        masks = row['masks']
        _require(type(masks) is list and 1 <= len(masks) <= 5, 'Input masks require one to five ports')
        if ports is None:
            ports = len(masks)
        _require(len(masks) == ports, 'Input recording port count changes')
        for mask in masks:
            integer(mask, 4095, 'input mask')
        total += frames
        _require(total <= MAX_FRAMES, 'Input frame count exceeds bound')
        if canonical and result:
            _require(result[-1]['masks'] != masks, 'Adjacent identical input runs must be merged')
        _append(result, frames, masks)
    return ports, total, result


def make_recording(source_path, runs, *, origin=None):
    """Bind explicit ordinary button runs to an exact raw source file."""
    source, pin = _source(source_path)
    ports, total, rows = _runs(runs, canonical=False)
    origin = dict(kind='scripted', metadata={}) if origin is None else deepcopy(origin)
    _require(type(origin) is dict and origin.get('kind') == 'scripted', 'Use import_bk2 for original movie provenance')
    value = dict(format=FORMAT, schema=1, source=source, ports=ports,
                 frame_count=total, runs=rows, origin=origin)
    value = validate_recording(value)
    pin.revalidate()
    return value


def validate_recording(value, source_path=None):
    _fields(value, {'format', 'schema', 'source', 'ports', 'frame_count', 'runs', 'origin'}, 'recording')
    _require(value['format'] == FORMAT and type(value['schema']) is int and value['schema'] == 1,
             'Unsupported input recording format')
    canonical_bytes(value)
    _source_fields(value['source'])
    _require(type(value['runs']) is list, 'Recording runs require a canonical list')
    ports, total, rows = _runs(value['runs'], canonical=True)
    integer(value['ports'], 5, 'recording ports', 1)
    integer(value['frame_count'], MAX_FRAMES, 'recording frames', 1)
    _require(ports == value['ports'] and total == value['frame_count'], 'Recording extent differs from runs')
    origin = value['origin']
    _require(type(origin) is dict, 'Input origin requires an object')
    if origin.get('kind') == 'scripted':
        _fields(origin, {'kind', 'metadata'}, 'scripted origin')
        _require(type(origin['metadata']) is dict and len(canonical_bytes(origin['metadata'])) <= 1024*1024,
                 'Scripted metadata exceeds bound')
    elif origin.get('kind') == 'bk2':
        _fields(origin, {'kind', 'profile', 'reference_pin', 'original', 'members',
                         'header', 'rom_binding', 'log_key', 'sync_settings', 'scope'}, 'BK2 origin')
        original = origin['original']
        _fields(original, {'sha256', 'size_bytes', 'base64'}, 'original BK2')
        integer(original['size_bytes'], MAX_BK2_BYTES, 'original BK2 bytes', 1)
        _digest(original['sha256'])
        _require(type(original['base64']) is str and len(original['base64']) <= (MAX_BK2_BYTES+2)//3*4,
                 'Original BK2 base64 exceeds bound')
        try:
            raw = base64.b64decode(original['base64'], validate=True)
        except ValueError as error:
            raise ValueError('Invalid original BK2 base64') from error
        _require(len(raw) == original['size_bytes'] and hashlib.sha256(raw).hexdigest() == original['sha256'],
                 'Original BK2 digest/size mismatch')
        expected_runs, expected_origin = _parse_bk2(raw, value['source'])
        _require(rows == expected_runs and origin == expected_origin, 'BK2 recording differs from retained original')
    else:
        raise ValueError('Unsupported input recording origin')
    if source_path is not None:
        actual, pin = _source(source_path)
        _require(actual == value['source'], 'Input source binding mismatch')
        pin.revalidate()
    return value


def load_recording(path, source_path=None):
    pin = _BoundFile(path, MAX_RECORDING_BYTES)
    raw = _bounded_read(path, MAX_RECORDING_BYTES)
    value = validate_recording(_json(raw), source_path)
    _require(raw == canonical_bytes(value), 'Recording requires canonical JSON and LF')
    pin.revalidate()
    return value


def write_recording(value, path):
    value = validate_recording(value)
    with Path(path).open('xb') as stream:
        stream.write(canonical_bytes(value))
    return value


def write_tick_script(recording, path, *, frame_ticks, start_ticks=0):
    """Export ordinary buttons using a caller-qualified constant frame period.

    This does not infer variable raster timing, import states or establish TAS
    synchronization. The consumer must bind the resulting file as an asset.
    """
    value=validate_recording(recording)
    integer(frame_ticks,(1<<64)-1,'frame tick period',1)
    integer(start_ticks,(1<<64)-1,'initial input tick')
    end=start_ticks+value['frame_count']*frame_ticks
    _require(end<1<<64,'Input tick timeline overflows uint64')
    release=any(value['runs'][-1]['masks'])
    count=len(value['runs'])+int(release)
    _require(count<=MAX_TICK_EVENTS,'Extended input script event capacity exceeded')
    recording_sha=hashlib.sha256(canonical_bytes(value)).hexdigest()
    lines=['PCE_INPUT 2','# source_sha256 '+value['source']['sha256'],
           '# recording_sha256 '+recording_sha,
           '# caller_declared_frame_ticks '+str(frame_ticks)]
    cursor=start_ticks
    for row in value['runs']:
        masks=row['masks']+[0]*(5-value['ports'])
        lines.append(' '.join(map(str,[cursor,*masks])))
        cursor+=row['frames']*frame_ticks
    if release:lines.append(str(end)+' 0 0 0 0 0')
    raw=('\n'.join(lines)+'\n').encode('ascii')
    _require(len(raw)<=MAX_TICK_SCRIPT_BYTES,'Extended input script byte capacity exceeded')
    with Path(path).open('xb') as stream:stream.write(raw)
    return dict(format='PCE_INPUT 2',frame_count=value['frame_count'],events=count,
                frame_ticks=frame_ticks,start_ticks=start_ticks,end_ticks=end,
                recording_sha256=recording_sha,source_sha256=value['source']['sha256'],
                sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw),
                scope='Caller-qualified constant frame period; input-only export, no synchronization claim.')


def _index(value):
    ends = []; total = 0
    for row in value['runs']:
        total += row['frames']; ends.append(total)
    return ends


def masks_at(recording, frame):
    return InputTimeline(recording).masks_at(frame)


def _slice(recording, ends, start, frames):
    result = []; index = bisect_right(ends, start)
    while frames:
        take = min(frames, ends[index]-start)
        _append(result, take, recording['runs'][index]['masks'])
        start += take; frames -= take; index += 1
    return result


@dataclass(frozen=True, slots=True, init=False)
class InputTimeline:
    """Validated, detached immutable button timeline for repeated bounded chunks.

    It does not cache file admission or source verification. Controllers retain
    their own raw recording/source checks around a trial; edits to the caller's
    dictionary cannot alter an already admitted timeline.
    """
    ports: int
    frame_count: int
    runs: tuple
    ends: tuple

    def __init__(self, recording):
        value = validate_recording(recording)
        object.__setattr__(self, 'ports', value['ports'])
        object.__setattr__(self, 'frame_count', value['frame_count'])
        object.__setattr__(self, 'runs', tuple((r['frames'], tuple(r['masks'])) for r in value['runs']))
        object.__setattr__(self, 'ends', tuple(_index(value)))

    def masks_at(self, frame):
        integer(frame, self.frame_count-1, 'recording frame')
        return self.runs[bisect_right(self.ends, frame)][1]

    def slice_runs(self, start, frames):
        integer(start, self.frame_count-1, 'recording slice start')
        integer(frames, self.frame_count-start, 'recording slice frames', 1)
        result = []; index = bisect_right(self.ends, start)
        while frames:
            take = min(frames, self.ends[index]-start)
            _append(result, take, self.runs[index][1])
            start += take; frames -= take; index += 1
        return result

    def generate_runs(self, *, cohort, seed, start_frame, frames, hold_frames=30):
        return _generate_runs(self, cohort=cohort, seed=seed, start_frame=start_frame,
                              frames=frames, hold_frames=hold_frames)


def slice_runs(recording, start, frames):
    return InputTimeline(recording).slice_runs(start, frames)


def generate_runs(recording, *, cohort, seed, start_frame, frames, hold_frames=30):
    """Generate chunk-independent ordinary input; no machine state is changed.

    SHA256(domain || little-endian-u64 seed || ASCII cohort || NUL || u64
    absolute hold index) defines each hold block. Random masks use five LE-u16
    words masked to 12 bits. Recorded blocks select a little-endian-u64 modulo
    the recording length and preserve consecutive source frames, wrapping.
    """
    return InputTimeline(recording).generate_runs(cohort=cohort, seed=seed, start_frame=start_frame,
                                                 frames=frames, hold_frames=hold_frames)


def _generate_runs(timeline, *, cohort, seed, start_frame, frames, hold_frames):
    _require(cohort in COHORTS, 'Unsupported replay cohort')
    integer(seed, (1 << 64)-1, 'random seed')
    integer(start_frame, MAX_FRAMES-1, 'generated frame start')
    integer(frames, MAX_FRAMES-start_frame, 'generated frame count', 1)
    integer(hold_frames, MAX_FRAMES, 'input hold frames', 1)
    result = []; cursor = start_frame; remaining = frames
    while remaining:
        block, within = divmod(cursor, hold_frames)
        raw = hashlib.sha256(b'pce-replay-sha256-counter-input-v1\0'+seed.to_bytes(8, 'little')+
                             cohort.encode('ascii')+b'\0'+block.to_bytes(8, 'little')).digest()
        take = min(remaining, hold_frames-within)
        if cohort == 'recorded_segments':
            source = (int.from_bytes(raw[:8], 'little')+within) % timeline.frame_count
            left = take
            while left:
                length = min(left, timeline.frame_count-source)
                for row in timeline.slice_runs(source, length):
                    _append(result, row['frames'], row['masks'])
                left -= length; source = 0
        else:
            masks = [int.from_bytes(raw[2*p:2*p+2], 'little') & 4095 for p in range(timeline.ports)]
            if cohort == 'random_no_menu':
                masks = [mask & ~MENU_MASK for mask in masks]
            _append(result, take, masks)
        cursor += take; remaining -= take
    return result


def _text(raw, label):
    try:
        value = raw.decode('utf-8-sig')
    except UnicodeError as error:
        raise ValueError('BK2 '+label+' requires UTF-8 text') from error
    _require('\0' not in value, 'BK2 text contains NUL')
    return value


def _bounded_read(path, maximum):
    with Path(path).open('rb') as stream:
        raw = stream.read(maximum+1)
    _require(len(raw) <= maximum, 'Input file exceeds bound')
    return raw


def _parse_bk2(raw, source):
    _require(type(raw) is bytes and 1 <= len(raw) <= MAX_BK2_BYTES, 'BK2 container exceeds bound')
    members = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zipped:
            infos = zipped.infolist()
            _require(1 <= len(infos) <= 32, 'BK2 member count exceeds bound')
            total = 0
            for info in infos:
                _require(info.filename in _ALLOWED_MEMBERS and info.filename not in members,
                         'Unsupported, duplicate or state-bearing BK2 member')
                _require(not info.is_dir() and not info.flag_bits & 1 and
                         info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                         'Unsupported BK2 member encoding')
                mode = info.external_attr >> 16
                _require(not stat.S_ISLNK(mode) and (not stat.S_IFMT(mode) or stat.S_ISREG(mode)),
                         'BK2 linked/non-file member refused')
                total += info.file_size
                _require(info.file_size <= MAX_BK2_BYTES and total <= MAX_BK2_EXPANDED_BYTES,
                         'Expanded BK2 exceeds bound')
                members[info.filename] = zipped.read(info)
    except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError) as error:
        raise ValueError('Invalid BK2 container') from error
    _require({'Header.txt', 'Input Log.txt'} <= set(members), 'BK2 header/input log missing')
    header = {}
    for line in _text(members['Header.txt'], 'header').splitlines():
        if not line:
            continue
        key, separator, value = line.partition(' ')
        _require(separator and re.fullmatch('[A-Za-z0-9_]+', key) and key not in header and len(line) <= 65536,
                 'Invalid/duplicate BK2 header field')
        header[key] = value
    _require(header.get('Platform') == 'PCE' and header.get('MovieVersion') in
             ('BizHawk v2.0', 'BizHawk v2.0.0', 'BizHawk v2.0 Tasproj v1.0', 'BizHawk v2.0 Tasproj v1.1'),
             'BK2 adapter requires PCE BizHawk v2.0 movie headers')
    # The pinned BK2 reader treats every nonblank LoopOffset, including 0, as looping.
    _require(not header.get('LoopOffset', '').strip(), 'BK2 looping playback is unsupported')
    for key in ('StartsFromSavestate', 'StartsFromSaveRam'):
        _require(header.get(key, 'False') in ('False', 'false', '0'), 'Foreign state/save-RAM movie start refused')
    _require(not header.get('SavestateBinaryBase64Blob') and not header.get('FirmwareSHA1'),
             'Foreign state/firmware movie binding is unsupported')
    digest = header.get('SHA1', '').lower()
    # BizHawk HeaderKeys explicitly documents this legacy field as CRC32/MD5/SHA1.
    # CRC32 is deliberately refused; neither hash normalization nor CRC-only binding is admitted.
    algorithm = {32:'md5', 40:'sha1'}.get(len(digest))
    _require(algorithm is not None, 'BK2 legacy SHA1 field requires exact MD5 or SHA1 digest')
    _digest(digest, len(digest))
    _require(digest == source[algorithm], 'BK2 ROM digest differs from exact raw source; normalization is not inferred')
    rom_binding = dict(header_field='SHA1', algorithm=algorithm, digest=digest, normalization='none')
    if header.get('SHA256'):
        _require(header['SHA256'].lower() == source['sha256'], 'BK2 ROM SHA256 differs from source')
    lines = _text(members['Input Log.txt'], 'input log').splitlines()
    _require(len(lines) >= 4 and lines[0] == '[Input]' and lines[-1] == '[/Input]' and
             lines[1].startswith('LogKey:'), 'Unsupported BK2 input-log structure')
    log_key = lines[1][7:]
    _require(log_key.startswith('#'), 'BK2 LogKey is required')
    groups = log_key.split('#')[1:]
    layout = []; port_numbers = []
    for group_index, group in enumerate(groups):
        fields = group.split('|')
        _require(fields[-1] == '', 'BK2 LogKey group must have trailing delimiter')
        names = fields[:-1]
        _require(all(names) or not names, 'BK2 LogKey contains an empty control')
        if all(name in ('Power', 'Reset') for name in names):
            _require(group_index == 0 and len(names) == len(set(names)), 'Unexpected BK2 global controls')
            layout.append((None, names, [])); continue
        parsed = [re.fullmatch(r'P([1-5]) (.+)', name) for name in names]
        _require(names and all(parsed), 'Unsupported BK2 controller layout')
        ports = {int(match[1])-1 for match in parsed}
        buttons = [match[2] for match in parsed]
        _require(len(ports) == 1 and len(buttons) == 8 and all(button in _BUTTONS for button in buttons),
                 'BK2 adapter supports standard two-button PCE pads only')
        bits = [_BUTTONS[button] for button in buttons]
        _require(set(bits) == {1,2,4,8,16,32,64,128}, 'Duplicate/missing BK2 button')
        port = next(iter(ports)); port_numbers.append(port); layout.append((port, names, bits))
    _require(port_numbers == list(range(len(port_numbers))) and 1 <= len(port_numbers) <= 5,
             'BK2 ports must be contiguous and ordered from P1')
    rows = []; frame_count = 0
    for line in lines[2:-1]:
        fields = line.split('|')
        _require(len(fields) == len(layout)+2 and fields[0] == fields[-1] == '',
                 'BK2 row extent differs from LogKey')
        masks = [0]*len(port_numbers)
        for text, (port, names, bits) in zip(fields[1:-1], layout):
            _require(len(text) == len(names) and all(33 <= ord(c) <= 126 and c != '|' for c in text),
                     'Unsupported BK2 input cell')
            if port is None:
                _require(set(text) <= {'.'}, 'BK2 reset/power action is unsupported')
            else:
                for character, bit in zip(text, bits):
                    if character != '.':
                        masks[port] |= bit
        frame_count += 1
        _require(frame_count <= MAX_FRAMES, 'BK2 frame count exceeds bound')
        _append(rows, 1, masks)
    _require(frame_count > 0, 'BK2 input log has no frames')
    sync = None
    if 'SyncSettings.json' in members:
        sync = _json(_text(members['SyncSettings.json'], 'sync settings'))
    origin = dict(kind='bk2', profile=BK2_PROFILE, reference_pin=BIZHAWK_PIN,
        original=dict(sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw),
                      base64=base64.b64encode(raw).decode('ascii')),
        members=[dict(name=name, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data))
                 for name,data in sorted(members.items())], header=header, rom_binding=rom_binding,
        log_key=log_key, sync_settings=sync,
        scope='Input-only conversion. Original core/settings retained as metadata, not admitted; no emulator state import or synchronization/coverage qualification.')
    return rows, origin


def import_bk2(movie_path, source_path):
    source, source_pin = _source(source_path)
    movie_pin = _BoundFile(movie_path, MAX_BK2_BYTES)
    raw = _bounded_read(movie_path, MAX_BK2_BYTES)
    rows, origin = _parse_bk2(raw, source)
    ports, frames, _ = _runs(rows, canonical=True)
    value = dict(format=FORMAT, schema=1, source=source, ports=ports,
                 frame_count=frames, runs=rows, origin=origin)
    value = validate_recording(value)
    source_pin.revalidate(); movie_pin.revalidate()
    return value


def main(argv=None):
    parser=argparse.ArgumentParser(description='Source-bound input-only replay recordings; no foreign states.')
    commands=parser.add_subparsers(dest='command',required=True)
    imported=commands.add_parser('import-bk2',help='Convert supported PCE two-button BK2 buttons, retaining exact original.')
    imported.add_argument('movie');imported.add_argument('--source',required=True)
    imported.add_argument('--output',required=True)
    checked=commands.add_parser('validate',help='Validate a canonical recording and optional exact raw source binding.')
    checked.add_argument('recording');checked.add_argument('--source')
    ticks=commands.add_parser('export-ticks',help='Export PCE_INPUT 2 with an explicitly qualified constant frame period.')
    ticks.add_argument('recording');ticks.add_argument('--source');ticks.add_argument('--output',required=True)
    ticks.add_argument('--frame-ticks',required=True,type=int);ticks.add_argument('--start-ticks',type=int,default=0)
    args=parser.parse_args(argv)
    try:
        if args.command=='import-bk2':
            value=import_bk2(args.movie,args.source)
            write_recording(value,args.output)
        elif args.command=='export-ticks':
            value=load_recording(args.recording,args.source)
            report=write_tick_script(value,args.output,frame_ticks=args.frame_ticks,start_ticks=args.start_ticks)
            print(json.dumps(dict(ok=True,source_verified=args.source is not None,**report),sort_keys=True))
            return 0
        else:
            value=load_recording(args.recording,args.source)
        summary=dict(ok=True,format=FORMAT,ports=value['ports'],frame_count=value['frame_count'],
                     run_count=len(value['runs']),source_sha256=value['source']['sha256'],
                     recording_sha256=hashlib.sha256(canonical_bytes(value)).hexdigest(),
                     origin=value['origin']['kind'],source_verified=args.source is not None,
                     scope='Input-only timeline; no emulator-state import or synchronization/coverage qualification.')
        if value['origin']['kind']=='bk2':
            summary['original_bk2_sha256']=value['origin']['original']['sha256']
        print(json.dumps(summary,sort_keys=True))
        return 0
    except (ValueError,OSError) as error:
        print(json.dumps(dict(ok=False,error=str(error)),sort_keys=True),file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
