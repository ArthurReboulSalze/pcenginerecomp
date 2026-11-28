"""Source-bound residual suggestions. Suggestions never declare executable code."""
from __future__ import annotations

from bisect import bisect_right
import hashlib
from pathlib import Path
import re


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} requires an integer {low}..{high}')
    return value


def analyze_atlas(atlas, source_path=None, *, min_gap=1, max_regions=4096,
                  padding=False, min_padding=64, pointer_range=None, pointer_base=None):
    """Rank unclassified spans and optionally inspect explicit raw-file bytes.

    Pointer targets use an explicitly supplied subtraction base. This is a
    caller-chosen file-coordinate hypothesis, never an inferred CPU mapping.
    Repeated 00/FF bytes suggest padding; they may still be executable or data.
    """
    from .coverage_atlas import validate_atlas, canonical_bytes
    atlas = validate_atlas(atlas, source_path)
    _integer(min_gap, 1, 2**63-1, 'minimum gap')
    _integer(max_regions, 1, 65536, 'maximum suggestions')
    _integer(min_padding, 2, 2**31-1, 'minimum padding run')
    if type(padding) is not bool:
        raise ValueError('padding requires a boolean')
    if (padding or pointer_range is not None) and source_path is None:
        raise ValueError('Byte analysis requires the exact bound source file')
    size = atlas['source']['size_bytes']
    ranges = atlas['ranges']
    starts = [row['start'] for row in ranges]

    def labels(offset):
        i = bisect_right(starts, offset)-1
        if i >= 0 and offset < ranges[i]['start']+ranges[i]['length']:
            return ranges[i]['nature']
        return ['unknown']

    gaps = []
    cursor = 0
    for row in ranges:
        if cursor < row['start']:
            gaps.append((cursor, row['start']-cursor))
        if row['nature'] == ['unknown']:
            gaps.append((row['start'], row['length']))
        cursor = row['start']+row['length']
    if cursor < size:
        gaps.append((cursor, size-cursor))
    # Adjacent explicit/implicit unknown spans form one residual, not fake
    # multiple discoveries caused by the producer's interval boundaries.
    merged = []
    for start, length in gaps:
        if merged and merged[-1][0]+merged[-1][1] == start:
            merged[-1] = (merged[-1][0], merged[-1][1]+length)
        else:
            merged.append((start, length))
    residuals = []
    for start, length in merged:
        if length < min_gap:
            continue
        neighbors = sorted(set((labels(start-1) if start else []) +
                               (labels(start+length) if start+length < size else [])))
        residuals.append(dict(start=start, length=length,
            reason='unclassified raw-file span', neighbor_natures=neighbors,
            priority=(1000000//length)+(100 if any(n == 'code' or n.startswith('code-') for n in neighbors) else 0)))
    residuals.sort(key=lambda row: (-row['priority'], row['start']))
    result = dict(format='pce-coverage-advice-1', schema=1, advisory=True,
        execution_evidence=False,
        atlas_sha256=hashlib.sha256(canonical_bytes(atlas)).hexdigest(),
        source=dict(atlas['source']),
        residuals=residuals[:max_regions], residual_count=len(residuals),
        residuals_truncated=len(residuals)>max_regions,
        padding_suggestions=[], padding_truncated=False, pointer_entries=[],
        assumptions=['File offsets are not CPU addresses.',
                     'Inferred padding and pointer targets do not establish code, execution or reachability.'])
    if padding:
        pending = None
        offset = 0

        def finish(run):
            if run is not None and run[1]-run[0] >= min_padding:
                if len(result['padding_suggestions']) < max_regions:
                    result['padding_suggestions'].append(dict(start=run[0],
                        length=run[1]-run[0], value=run[2], evidence='inferred',
                        reason='uniform 00/FF run; inspect before treating as padding'))
                else:
                    result['padding_truncated'] = True

        with Path(source_path).open('rb') as stream:
            while block := stream.read(65536):
                for match in re.finditer(b'\x00+|\xff+', block):
                    start, end, byte = offset+match.start(), offset+match.end(), block[match.start()]
                    if pending is not None and pending[1] == start and pending[2] == byte:
                        pending = (pending[0], end, byte)
                    else:
                        finish(pending)
                        pending = (start, end, byte)
                    if end < offset+len(block):
                        finish(pending)
                        pending = None
                offset += len(block)
                if pending is not None and pending[1] < offset:
                    finish(pending)
                    pending = None
            finish(pending)
        result['padding_bytes_scanned'] = offset
    if pointer_range is not None:
        if type(pointer_range) not in (tuple, list) or len(pointer_range) != 2:
            raise ValueError('Pointer range requires start,length')
        start, length = pointer_range
        _integer(start, 0, size-1, 'pointer start')
        _integer(length, 2, 32768, 'pointer range length')
        if length % 2 or start+length > size:
            raise ValueError('Pointer range requires complete bounded 16-bit entries')
        _integer(pointer_base, -2**31, 2**31-1, 'explicit pointer base')
        with Path(source_path).open('rb') as stream:
            stream.seek(start)
            raw = stream.read(length)
        if len(raw) != length:
            raise ValueError('Source changed during pointer inspection')
        for i in range(0, length, 2):
            value = int.from_bytes(raw[i:i+2], 'little')
            target = value-pointer_base
            result['pointer_entries'].append(dict(start=start+i, value=value,
                target_offset=target if 0 <= target < size else None,
                target_natures=labels(target) if 0 <= target < size else [],
                evidence='caller_mapping_hypothesis'))
        result['pointer_mapping'] = dict(encoding='little-endian-u16', subtraction_base=pointer_base)
    elif pointer_base is not None:
        raise ValueError('Pointer base requires an explicit pointer range')
    validate_atlas(atlas, source_path)
    return result
