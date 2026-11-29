"""Bounded input-only exploration with fresh own-package checkpoint forks.

This is a developer discovery controller, not a campaign player or a save
converter. A callback runner may supply independently owned execution; TCPRunner
uses the supported headless package launcher. No PC/register/memory/IRQ forcing
is performed. Every accepted coverage key comes from a complete raw capture.

Exploration concepts informed by r043v/deepeel at
a9050514293c2e82f5f89faf8fc9d61745f1fdce and r043v/m0boy at
1725a80847851dfa08584a48af3240b1ae5f5067. This implementation is authored here
using the toolkit's supported controllers; no third-party code was copied.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from pcerecomp import project
from pcerecomp.abi import ABI
from pcerecomp.capture import load_capture
from scripts.dev_client import DevClient
from scripts.dev_route import run_plan, validate_plan, _quiescence_projection

FORMAT = 'pce-input-exploration-1'
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_PARTIAL_FILES = 4096
HELPERS = ('scripts/dev_explore.py', 'scripts/dev_client.py',
           'scripts/dev_route.py', 'scripts/dev_journal.py')


class ExploreError(ValueError):
    pass


class ExploreLimit(ExploreError):
    pass


def _require(value, message):
    if not value:
        raise ExploreError(message)


def _integer(value, low, high, name):
    _require(type(value) is int and low <= value <= high, name + ' outside integer bounds')
    return value


def _encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _ordinary(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        _require(not part.is_symlink(), 'Links are unsupported in exploration paths')
        if part.exists():
            st = part.stat()
            _require(not getattr(st, 'st_file_attributes', 0) & 0x400,
                     'Reparse points are unsupported in exploration paths')
    return path


def _read(path, maximum=MAX_ARTIFACT_BYTES):
    path = _ordinary(path)
    before = path.stat()
    _require(path.is_file() and before.st_nlink == 1 and before.st_size <= maximum,
             'Exploration requires a bounded ordinary single-link file')
    with path.open('rb') as stream:
        # Bound the allocation to the already checked file, not the maximum
        # supported artifact. The extra byte still detects concurrent growth.
        raw = stream.read(before.st_size + 1)
    after = path.stat()
    _require(len(raw) <= maximum and len(raw) == before.st_size
             and (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
             == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
             'Exploration input changed during read')
    return raw


def _pin(path):
    path = _ordinary(path)
    raw = _read(path)
    return dict(path=str(path), sha256=_sha(raw), size_bytes=len(raw))


def _check(pin):
    _require(type(pin) is dict and set(pin) == {'path', 'sha256', 'size_bytes'}, 'Invalid artifact binding')
    raw = _read(pin['path'])
    _require(len(raw) == pin['size_bytes'] and _sha(raw) == pin['sha256'], 'Bound exploration artifact changed')
    return raw


def _write(path, value):
    path = _ordinary(path)
    raw = _encoded(value)
    _require(len(raw) <= MAX_JSON_BYTES, 'Exploration JSON bound exceeded')
    with path.open('xb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    return _pin(path)


def _json(path):
    def pairs(items):
        out = {}
        for key, value in items:
            _require(key not in out, 'Duplicate exploration JSON field')
            out[key] = value
        return out
    return json.loads(_read(path, MAX_JSON_BYTES), object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ExploreError('Nonfinite JSON')))


def _sources():
    return {name: _sha(_read(ROOT / name)) for name in HELPERS}


def package_binding(descriptor, build):
    """Audit a package without launching; retain exact SDK/package/helper pins.

    TCPRunner repeats official prepare_launch admission for every child. This
    binding is neither a replacement for those audits nor a portable package.
    """
    plan = project.prepare_launch(Path(descriptor), Path(build))
    return dict(schema=1, sdk=project.source_identity(ROOT), helpers=_sources(),
                package=plan['binding'], artifacts=[_pin(descriptor),
                _pin(plan['build_receipt']['path']), _pin(plan['binary'])])


def _binding(binding):
    _require(type(binding) is dict and set(binding) == {'schema', 'sdk', 'helpers', 'package', 'artifacts'}
             and type(binding['schema']) is int and binding['schema'] == 1, 'Invalid exploration binding')
    _require(binding['sdk'] == project.source_identity(ROOT) and binding['helpers'] == _sources(),
             'SDK or exploration controller changed')
    _require(type(binding['package']) is dict and type(binding['artifacts']) is list
             and 1 <= len(binding['artifacts']) <= 256, 'Missing exact package artifacts')
    for pin in binding['artifacts']:
        _check(pin)


def _plan(choice, seconds):
    _require(type(choice) is dict and set(choice) == {'port', 'mask', 'frames'}, 'Invalid input choice')
    # A single ordinary input pulse; the checkpoint is saved only after release.
    return validate_plan(dict(schema=2, max_frames=choice['frames'], max_seconds=seconds,
        steps=[dict(op='pulse', **choice), dict(op='checkpoint', name='child.pcec')]))


def initialize(directory, *, binding, seed_checkpoint, choices, max_cases=64,
               max_depth=4, max_frames=10000, max_identities=65536,
               expand='all', case_seconds=30):
    """Create a NEW private frontier. Choices are explicit port/mask/frames.

    expand='all' performs bounded exhaustive input branching. Optional
    expand='novelty' is a heuristic that forks only on new full source keys and
    can miss later discoveries reached through previously observed routines.
    Completion describes only the chosen bounded policy. Exact complete
    checkpoint hashes alone deduplicate states; no liveness equivalence is used.
    """
    _binding(binding)
    _integer(max_cases, 1, 100000, 'max_cases'); _integer(max_depth, 1, 1000, 'max_depth')
    _integer(max_frames, 1, 10000000, 'max_frames'); _integer(max_identities, 1, 1048576, 'max_identities')
    _require(type(case_seconds) in (int, float) and math.isfinite(case_seconds)
             and 0 < case_seconds <= 3600, 'Invalid case_seconds')
    _require(expand in ('novelty', 'all'), 'Unknown exploration expansion policy')
    _require(type(choices) is list and 1 <= len(choices) <= 64, 'Expected 1..64 explicit choices')
    for choice in choices:
        _plan(choice, case_seconds)
    _require(len({_sha(_encoded(c)) for c in choices}) == len(choices), 'Duplicate input choices')
    seed = _pin(seed_checkpoint)
    config = dict(format=FORMAT, schema=1, binding=copy.deepcopy(binding), seed=seed,
        choices=copy.deepcopy(choices), limits=dict(max_cases=max_cases, max_depth=max_depth,
        max_frames=max_frames, max_identities=max_identities, case_seconds=case_seconds), expand=expand)
    directory = _ordinary(directory)
    directory.mkdir(exist_ok=False)
    (directory / 'cases').mkdir()
    (directory / 'claims').mkdir()
    config_pin = _write(directory / 'config.json', config)
    state = _initial(config, config_pin['sha256'])
    _save(directory, state)
    return copy.deepcopy(state)


def _initial(config, config_sha256):
    state = dict(format=FORMAT, schema=1, config_sha256=config_sha256, generation=0,
        status='pending', claimed_cases=0, accepted_frames=0, requested_frames=0, coverage=[], checkpoint_hashes=[config['seed']['sha256']],
        nodes=[], imported_work_is_fresh=False)
    state['caps'] = []
    state['config_sha256'] = config_sha256
    state['checkpoint_hashes'] = [config['seed']['sha256']]
    _children(state, 'seed', config['seed'], 0, config)
    return state


def _children(state, parent, checkpoint, depth, config):
    if depth >= config['limits']['max_depth']:
        return
    for index, choice in enumerate(config['choices']):
        if len(state['nodes']) >= config['limits']['max_cases']:
            if 'max_cases expansion' not in state['caps']:
                state['caps'].append('max_cases expansion')
            return
        node = dict(id=len(state['nodes']), parent=parent, checkpoint=copy.deepcopy(checkpoint),
                    depth=depth + 1, choice=index, status='pending', attempts=[])
        state['nodes'].append(node)


def _save(directory, state):
    state['generation'] += 1
    temporary = directory / ('.frontier-' + uuid.uuid4().hex + '.json')
    _write(temporary, state)
    _ordinary(directory / 'frontier.json')
    os.replace(temporary, directory / 'frontier.json')


@contextmanager
def _lock(directory):
    path = _ordinary(directory / 'controller.lock')
    with path.open('a+b') as stream:
        _require(os.fstat(stream.fileno()).st_nlink == 1, 'Controller lock must be a single-link owned file')
        if stream.tell() == 0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == 'nt':
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _keys(capture):
    return sorted({(row['pc'], tuple(row['mpr']), tuple(row['data'])) for row in capture['observations']})


def _key_json(keys):
    return [[pc, list(mpr), list(data)] for pc, mpr, data in sorted(keys)]


def _key_set(keys):
    return {(pc, tuple(mpr), tuple(data)) for pc, mpr, data in keys}


def _result(result, case, parent, plan):
    required = {'checkpoint', 'capture', 'final_report', 'before', 'status', 'route_report', 'natural_quit'}
    _require(type(result) is dict and required <= set(result) <= required | {'evidence'}, 'Invalid runner result fields')
    _require(result['natural_quit'] is True and result['route_report'].get('ok') is True,
             'Runner did not complete route and naturally quit')
    _require(result['route_report'].get('advanced_frames') == plan['max_frames'], 'Input frame count differs')
    _require(result['route_report'].get('plan') == plan, 'Executed input plan differs')
    pins = {}
    for name in ('checkpoint', 'capture', 'final_report'):
        path = _ordinary(result[name])
        _require(path.is_relative_to(case) and path != case, 'Runner artifacts must belong to its new case directory')
        pins[name] = _pin(path)
    evidence = {}
    if 'evidence' in result:
        _require(type(result['evidence']) is dict and 1 <= len(result['evidence']) <= 32,
                 'Invalid runner evidence collection')
        for name, path in result['evidence'].items():
            _require(type(name) is str and re.fullmatch('[a-z][a-z0-9_-]{0,63}', name), 'Invalid runner evidence name')
            path = _ordinary(path)
            _require(path.is_relative_to(case) and path != case, 'Runner evidence must belong to its case')
            evidence[name] = _pin(path)
    boundaries = result['route_report'].get('checkpoints')
    _require(type(boundaries) is list and len(boundaries) == 1 and boundaries[0].get('verified') is True,
             'Missing verified checkpoint boundary')
    saved = boundaries[0]['response']['checkpoint']
    _require(saved['sha256'] == pins['checkpoint']['sha256'], 'Saved checkpoint bytes differ from server receipt')
    capture, _ = load_capture(Path(pins['capture']['path']))
    _require(capture['runtime_abi'] == ABI, 'Fresh exploration capture requires the current runtime ABI')
    _require(capture['complete'] is True and capture['dropped_instructions'] == 0
             and capture['unreadable_instructions'] == 0, 'Incomplete or lossy capture')
    before, after = result['before'], result['status']
    _require(before.get('paused') is True and after.get('paused') is True, 'Unsettled checkpoint fork')
    origin = before['host']['checkpoint']
    _require(origin['resumed'] is True and origin['origin']['sha256'] == parent['sha256'], 'Wrong imported checkpoint')
    _require(origin['window'] == dict(ticks=0, native_steps=0, interpreter_steps=0), 'Fork contains unreported fresh work')
    _require(after['host']['checkpoint']['origin'] == origin['origin'], 'Checkpoint origin changed')
    _require(capture.get('checkpoint_origin') == origin['origin'], 'Capture has wrong imported origin')
    _require(after['frame'] - before['frame'] == plan['max_frames'], 'Actual frame advance differs')
    for field in ('frame', 'ticks'):
        _require(saved[field] == after[field] and before[field] == origin['origin'][field],
                 'Checkpoint boundary clock differs')
    window = after['host']['checkpoint']['window']
    _integer(window['ticks'], 0, (1 << 64) - 1, 'fresh ticks')
    for field, hits in (('native_steps', 'native_hits'), ('interpreter_steps', 'interpreted_hits')):
        _integer(window[field], 0, (1 << 64) - 1, field)
        _require(sum(row[hits] for row in capture['observations']) == window[field], 'Capture/fresh retirement mismatch')
        _require(after['host'][field] - before['host'][field] == window[field], 'Imported work counted as fresh')
        _require(saved[field] == after['host'][field] and before['host'][field] == origin['origin'][field],
                 'Checkpoint boundary tier counters differ')
    _require(after['ticks'] - before['ticks'] == window['ticks'], 'Fresh tick accounting differs')
    final = _json(pins['final_report']['path'])
    _require(final.get('stop') == 'dev_quit', 'Guest fault or forced termination')
    _integer(final.get('guard_misses'), 0, (1 << 64) - 1, 'final guard_misses')
    for field in ('native_steps', 'interpreter_steps'):
        _require(final[field] == after['host'][field], 'Final report differs from paused state')
    for pin in pins.values():
        _check(pin)
    for pin in evidence.values():
        _check(pin)
    _check(parent)
    return dict(artifacts=pins, evidence=evidence, before=before, status=after, route_report=result['route_report'],
                natural_quit=True, fresh_work=window, imported_origin=origin['origin'],
                imported_audio=origin.get('audio_origin'), guard_misses=final.get('guard_misses'),
                source_keys=_key_json(_keys(capture)))


def _functional(state):
    """The mutable frontier is a checked projection, never an admission cache."""
    return {key: value for key, value in state.items() if key not in ('generation', 'status')}


def _status(state):
    statuses = {node['status'] for node in state['nodes']}
    return ('running' if 'running' in statuses else 'pending' if 'pending' in statuses else
            'capped' if 'capped' in statuses or state['caps'] else 'failed' if 'failed' in statuses else 'complete')


def _node_identity(node):
    return {name: copy.deepcopy(node[name]) for name in ('id', 'parent', 'checkpoint', 'depth', 'choice')}


def _diagnostics(case):
    """Retain failed bytes without parsing them as a successful execution."""
    pins = []
    if case.exists():
        for path in sorted(case.rglob('*')):
            _ordinary(path)
            if path.is_file() and path != case / 'receipt.json':
                _require(len(pins) < MAX_PARTIAL_FILES, 'Failed diagnostic artifact count exceeds bound')
                pins.append(_pin(path))
    return pins


def _check_failed(receipt, case):
    """Failure/cap stays failed/capped even when all retained pins revalidate."""
    pins = receipt.get('diagnostic_artifacts', [])
    _require(type(pins) is list and len(pins) <= MAX_PARTIAL_FILES, 'Invalid failed diagnostic pins')
    for pin in pins:
        _require(_ordinary(pin['path']).is_relative_to(case), 'Failed diagnostic escaped its original case')
        _check(pin)
    retained = receipt.get('retained_result')
    if retained is not None:
        _require(type(retained) is dict, 'Invalid retained failed result')
        for pin in [*retained['artifacts'].values(), *retained['evidence'].values()]:
            _require(_ordinary(pin['path']).is_relative_to(case), 'Retained capped artifact escaped its case')
            _check(pin)


def _accept(state, node, qualified, config):
    keys = _key_set(qualified['source_keys']); previous = _key_set(state['coverage']); union = previous | keys
    if len(union) > config['limits']['max_identities']:
        raise ExploreLimit('Exact source identity union exceeds explicit limit; capture retained, not truncated')
    new = keys - previous; checkpoint = qualified['artifacts']['checkpoint']
    duplicate = checkpoint['sha256'] in state['checkpoint_hashes']
    node['status'] = 'complete'; state['coverage'] = _key_json(union)
    state['accepted_frames'] += config['choices'][node['choice']]['frames']
    if not duplicate:
        state['checkpoint_hashes'].append(checkpoint['sha256'])
        if new or config['expand'] == 'all':
            _children(state, node['id'], checkpoint, node['depth'], config)
    return len(new), duplicate


def _resume(directory, recover_interrupted):
    config = _json(directory / 'config.json'); cached = _json(directory / 'frontier.json')
    _require(config.get('format') == cached.get('format') == FORMAT
             and type(config.get('schema')) is int and config['schema'] == 1
             and type(cached.get('schema')) is int and cached['schema'] == 1, 'Unsupported exploration state')
    config_sha = _sha(_read(directory / 'config.json'))
    _require(cached['config_sha256'] == config_sha, 'Exploration configuration changed')
    _binding(config['binding']); _check(config['seed'])
    state = _initial(config, config_sha)
    claims_root = _ordinary(directory / 'claims')
    names = sorted(child.name for child in claims_root.iterdir())
    claim_names = [name for name in names if re.fullmatch(r'claim-\d{8}\.json', name)]
    interruptions = {name for name in names if re.fullmatch(r'claim-\d{8}\.interrupted\.json', name)}
    _require(len(names) == len(claim_names) + len(interruptions)
             and len(claim_names) <= config['limits']['max_frames'], 'Invalid or unbounded claim journal')
    _require(interruptions <= {name[:-5] + '.interrupted.json' for name in claim_names},
             'Interruption evidence has no original claim')
    incomplete_before = None; incomplete_node = None; expected_cases = set(); retirement_views = []
    for sequence, name in enumerate(claim_names):
        _require(name == 'claim-%08d.json' % sequence, 'Claim journal is not contiguous')
        path = claims_root / name; claim = _json(path)
        _require(type(claim) is dict and set(claim) == {'schema', 'sequence', 'config_sha256', 'node',
                 'directory', 'plan', 'plan_sha256'} and type(claim['schema']) is int and claim['schema'] == 1,
                 'Invalid immutable claim')
        _require(claim['sequence'] == sequence and claim['config_sha256'] == config_sha,
                 'Claim configuration/sequence differs')
        pending = [node for node in state['nodes'] if node['status'] == 'pending']
        # Input-frame caps do not create claims or run a host.
        while pending and state['requested_frames'] + config['choices'][pending[0]['choice']]['frames'] > config['limits']['max_frames']:
            pending[0].update(status='capped', reason='explicit case/frame limit'); pending = pending[1:]
        _require(bool(pending), 'Claim is outside the bounded frontier')
        node = pending[0]
        _require(claim['node'] == _node_identity(node), 'Claim parent/depth/choice/checkpoint differs from reconstructed tree')
        _check(node['checkpoint'])
        plan = _plan(config['choices'][node['choice']], config['limits']['case_seconds'])
        _require(claim['plan'] == plan and claim['plan_sha256'] == _sha(_encoded(plan)), 'Claim plan differs')
        case = directory / 'cases' / ('case-%06d' % node['id']) / ('attempt-%06d' % len(node['attempts']))
        _require(claim['directory'] == str(case), 'Claim output directory differs')
        expected_cases.add(str(case))
        before = copy.deepcopy(state)
        attempt = dict(directory=str(case), plan_sha256=claim['plan_sha256'], claim=_pin(path))
        node['attempts'].append(attempt); node['status'] = 'running'
        state['claimed_cases'] += 1; state['requested_frames'] += plan['max_frames']
        interruption = claims_root / ('claim-%08d.interrupted.json' % sequence)
        if interruption.name in interruptions:
            if sequence == len(claim_names)-1:
                # The retirement receipt is durable before its pending-frontier
                # update. Recover exactly either side of that write boundary.
                retirement_views.extend((before, copy.deepcopy(state)))
            failure = _json(interruption)
            _require(set(failure) == {'schema', 'status', 'claim', 'partial_artifacts', 'reason'}
                     and type(failure.get('schema')) is int and failure['schema'] == 1 and failure.get('status') == 'failed'
                     and failure.get('claim') == attempt['claim'], 'Interrupted claim evidence differs')
            _require(type(failure['partial_artifacts']) is list and len(failure['partial_artifacts']) <= MAX_PARTIAL_FILES,
                     'Interrupted artifact count exceeds bound')
            retained_paths = []
            for pin in failure['partial_artifacts']:
                _require(_ordinary(pin['path']).is_relative_to(case), 'Interrupted artifact escaped its original case')
                retained_paths.append(pin['path'])
                _check(pin)
            actual_paths = sorted(str(_ordinary(path)) for path in case.rglob('*') if path.is_file()) if case.exists() else []
            _require(sorted(set(retained_paths)) == sorted(retained_paths) == actual_paths,
                     'Interrupted output membership differs')
            attempt['interrupted_receipt'] = _pin(interruption); node['status'] = 'pending'
            continue
        receipt_path = case / 'receipt.json'
        cached_node = next((item for item in cached['nodes'] if item.get('id') == node['id']), None)
        cached_attempt = (cached_node['attempts'][-1] if cached_node and cached_node.get('attempts') else {})
        committed = (cached_attempt.get('claim') == attempt['claim'] and 'receipt' in cached_attempt)
        if receipt_path.exists() and (sequence < len(claim_names)-1 or committed):
            _require(_sha(_read(case / 'plan.json')) == claim['plan_sha256'], 'Attempt plan changed')
            receipt = _json(receipt_path); attempt['receipt'] = _pin(receipt_path)
            _require(receipt.get('schema') == 1 and receipt.get('node') == node['id'], 'Invalid attempt receipt')
            if receipt['status'] == 'complete':
                _require(receipt['config_sha256'] == config_sha and receipt['parent_checkpoint'] == node['checkpoint']
                         and receipt['plan_sha256'] == claim['plan_sha256'], 'Completed receipt binding differs')
                retained = receipt['result']
                actual = {key: retained[key] for key in ('before', 'status', 'route_report', 'natural_quit')}
                actual.update({key: pin['path'] for key, pin in retained['artifacts'].items()})
                if retained['evidence']:
                    actual['evidence'] = {key: pin['path'] for key, pin in retained['evidence'].items()}
                checked = _result(actual, case, node['checkpoint'], plan)
                _require(checked == retained, 'Retained execution result changed')
                new, duplicate = _accept(state, node, checked, config)
                _require(receipt['new_source_keys'] == new and receipt['duplicate_checkpoint'] is duplicate
                         and receipt['imported_work_is_fresh'] is False, 'Retained discovery accounting differs')
            else:
                _require(receipt['status'] in ('failed', 'capped') and receipt.get('execution_qualified') is False,
                         'Invalid failed attempt receipt')
                _check_failed(receipt, case)
                node['status'] = receipt['status']
        else:
            _require(sequence == len(claim_names)-1, 'Unretired claim precedes another attempt')
            incomplete_before, incomplete_node = before, node
            if (case / 'plan.json').exists():
                _require(_sha(_read(case / 'plan.json')) == claim['plan_sha256'], 'Interrupted plan changed')
    # Detect unclaimed output rather than deleting, adopting or reusing it.
    actual_cases = set()
    for case_parent in (directory / 'cases').iterdir():
        _ordinary(case_parent); _require(case_parent.is_dir(), 'Unexpected cases member')
        _require(str(case_parent) in {str(Path(case).parent) for case in expected_cases}, 'Unclaimed case directory')
        for case in case_parent.iterdir():
            _ordinary(case); _require(case.is_dir(), 'Unexpected attempt member'); actual_cases.add(str(case))
    _require(actual_cases <= expected_cases, 'Unclaimed attempt output requires investigation')
    # Some capped pending nodes have no attempt. Recompute only justified caps.
    for node, retained in zip(state['nodes'], cached['nodes']):
        if node['status'] == 'pending' and retained.get('status') == 'capped':
            _require(state['requested_frames'] + config['choices'][node['choice']]['frames'] > config['limits']['max_frames'],
                     'Unjustified frontier cap')
            node.update(status='capped', reason='explicit case/frame limit')
    matched = _functional(cached) == _functional(state)
    # A durable claim may precede its running-frontier publication. Its exact
    # former state is reconstructible; only explicit interruption recovery may
    # close that narrow write boundary, never an arbitrary edited projection.
    before_match = incomplete_before is not None and _functional(cached) == _functional(incomplete_before)
    retired_match = next((view for view in retirement_views if _functional(cached) == _functional(view)), None)
    _require(matched or (recover_interrupted and (before_match or retired_match is not None)),
             'Mutable frontier differs from immutable claim/receipt reconstruction')
    valid_status = cached['status'] == _status(state)
    if before_match and recover_interrupted:
        valid_status = valid_status or cached['status'] == _status(incomplete_before)
    if retired_match is not None and recover_interrupted:
        valid_status = valid_status or cached['status'] == _status(retired_match)
    _integer(cached['generation'], 0, (1 << 64)-1, 'frontier generation')
    _require(valid_status,
             'Invalid frontier status/generation')
    state['generation'] = cached['generation']
    if incomplete_node is not None:
        _require(recover_interrupted, 'Interrupted claim requires explicit recovery after retiring its owned host')
        attempt = incomplete_node['attempts'][-1]; case = Path(attempt['directory'])
        partial = []
        if case.exists():
            for path in sorted(case.rglob('*')):
                _ordinary(path)
                if path.is_file():
                    _require(len(partial) < MAX_PARTIAL_FILES, 'Interrupted artifact count exceeds bound')
                    partial.append(_pin(path))
        failure = dict(schema=1, status='failed', claim=attempt['claim'], partial_artifacts=partial,
                       reason='interrupted controller; no host completion assumed')
        sequence = state['claimed_cases']-1
        attempt['interrupted_receipt'] = _write(claims_root / ('claim-%08d.interrupted.json' % sequence), failure)
        incomplete_node['status'] = 'pending'
    state['status'] = _status(state)
    _save(directory, state)
    return config, state


def explore(directory, runner, *, max_cases=None, recover_interrupted=False):
    """Run pending children using runner(parent_checkpoint, plan, new_case_dir).

    A callback is a caller-trusted execution adapter, not an independent oracle.
    Consistent raw reports establish discovery evidence, not hardware, campaign,
    whole-game coverage or independent native qualification.

    max_cases optionally limits this invocation, preserving pending work. The
    immutable configuration bounds the entire experiment. A crashed claim is
    retried only in a new attempt directory, retaining its interruption receipt.
    Callers must retire any former owned guest before resuming after a crash.
    """
    directory = _ordinary(directory)
    _require(callable(runner), 'Runner must be callable')
    _require(type(recover_interrupted) is bool, 'recover_interrupted requires a boolean')
    with _lock(directory):
        config, state = _resume(directory, recover_interrupted)
        budget = config['limits']['max_cases'] if max_cases is None else _integer(max_cases, 0, 100000, 'invocation max_cases')
        count = 0
        while count < budget:
            pending = [node for node in state['nodes'] if node['status'] == 'pending']
            if not pending:
                break
            node = pending[0]; choice = config['choices'][node['choice']]
            if state['requested_frames'] + choice['frames'] > config['limits']['max_frames']:
                node['status'] = 'capped'; node['reason'] = 'explicit case/frame limit'; continue
            plan = _plan(choice, config['limits']['case_seconds'])
            case_parent = directory / 'cases' / ('case-%06d' % node['id'])
            case = case_parent / ('attempt-%06d' % len(node['attempts']))
            _ordinary(case)
            attempt = dict(directory=str(case), plan_sha256=_sha(_encoded(plan)))
            sequence = state['claimed_cases']
            claim = dict(schema=1, sequence=sequence, config_sha256=state['config_sha256'],
                node=_node_identity(node), directory=str(case), plan=plan, plan_sha256=attempt['plan_sha256'])
            attempt['claim'] = _write(directory / 'claims' / ('claim-%08d.json' % sequence), claim)
            node['attempts'].append(attempt); node['status'] = 'running'
            state['requested_frames'] += choice['frames']
            state['claimed_cases'] += 1; state['status'] = 'running'; _save(directory, state)
            qualified = None
            try:
                if not case_parent.exists():
                    case_parent.mkdir()
                case.mkdir(exist_ok=False)
                _write(case / 'plan.json', plan)
                _binding(config['binding']); _check(node['checkpoint'])
                actual = runner(Path(node['checkpoint']['path']), copy.deepcopy(plan), case)
                qualified = _result(actual, case, node['checkpoint'], plan)
                _binding(config['binding'])
                # Compute admission on a detached projection before committing
                # the immutable receipt or modifying the live frontier.
                updated = copy.deepcopy(state)
                new, duplicate = _accept(updated, updated['nodes'][node['id']], qualified, config)
                receipt = dict(schema=1, status='complete', node=node['id'], config_sha256=state['config_sha256'],
                    parent_checkpoint=node['checkpoint'], plan_sha256=attempt['plan_sha256'], result=qualified,
                    new_source_keys=new, duplicate_checkpoint=duplicate, imported_work_is_fresh=False)
                attempt['receipt'] = _write(case / 'receipt.json', receipt)
                updated['nodes'][node['id']]['attempts'][-1]['receipt'] = attempt['receipt']
                state = updated
            except Exception as error:
                node['status'] = 'capped' if isinstance(error, ExploreLimit) else 'failed'
                attempt['receipt'] = _write(case / 'receipt.json', dict(schema=1, status=node['status'],
                    node=node['id'], error=dict(type=type(error).__name__, message=str(error)),
                    retained_result=qualified, diagnostic_artifacts=_diagnostics(case),
                    execution_qualified=False, imported_work_is_fresh=False))
            state['status'] = _status(state)
            _save(directory, state); count += 1
        state['status'] = _status(state)
        _save(directory, state)
        return copy.deepcopy(state)


class TCPRunner:
    """Fresh headless own-package process per child, with durable TCP journal.

    Desktop builds are refused in v1: this controller does not select a GPU or
    take the owner's display. Independent reference forks can use reference=True.
    Package admission remains official and is repeated immediately before spawn.
    """
    def __init__(self, descriptor, build, *, reference=False, capture_limit=65536, memory_ranges=()):
        self.descriptor, self.build = Path(descriptor), Path(build)
        _require(type(reference) is bool, 'reference must be boolean')
        self.reference = reference
        self.capture_limit = _integer(capture_limit, 1, 65536, 'capture_limit')
        _require(type(memory_ranges) in (tuple,list) and len(memory_ranges) <= 64, 'Expected at most 64 read-only ranges')
        self.memory_ranges = []
        total = 0
        for pair in memory_ranges:
            _require(type(pair) in (tuple,list) and len(pair) == 2, 'Memory range requires address,length')
            address, length = pair
            _integer(address,0,0x1FFFFF,'memory range address'); _integer(length,1,8192,'memory range length')
            _require(address+length <= 0x200000, 'Memory range exceeds physical bus')
            _require(not any(address < old+size and old < address+length for old,size in self.memory_ranges),
                     'Read-only ranges must not overlap or duplicate')
            total += length; _require(total <= 8192, 'Read-only range bytes exceed 8192')
            self.memory_ranges.append((address,length))

    def _memory(self, client, status, case):
        if not self.memory_ranges:
            return {}
        _require(status.get('paused') is True and status.get('local_paused') is False,
                 'Memory snapshot requires settled network pause')
        rows = [dict(address=address, data=client.read_memory_block(address,length).hex())
                for address,length in self.memory_ranges]
        after = client.call('status')
        _require(_quiescence_projection(status) == _quiescence_projection(after),
                 'Guest changed during read-only memory snapshot')
        _write(case/'memory.json',dict(schema=1, read_only=True, ranges=rows,
                                     status_before=status,status_after=after))
        return dict(memory=case/'memory.json')

    def __call__(self, parent_checkpoint, plan, case):
        case = _ordinary(case); checkpoints = case / 'checkpoints'; checkpoints.mkdir()
        raw = _read(parent_checkpoint)
        with (checkpoints / 'parent.pcec').open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        capture = case / 'capture.json'
        launch = project.prepare_launch(self.descriptor, self.build, dev_port=0, start_paused=True,
            checkpoint_dir=checkpoints, checkpoint_load='parent.pcec', reference_enabled=True,
            code_capture=capture, capture_limit=self.capture_limit)
        built = _json(self.build / 'build-receipt.json')
        _require(built.get('desktop') is False, 'TCPRunner v1 requires a headless consumer build')
        _write(case / 'launch.json', launch)
        argv = launch['command']
        stdout_path, stderr_path = case / 'final.json', case / 'stderr.log'
        with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                env=dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_RENDER_DRIVER='software', SDL_AUDIODRIVER='dummy'),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                deadline = time.monotonic() + 30
                while True:
                    text = stderr_path.read_text(encoding='utf-8', errors='replace')
                    found = re.search(r'PCE_DEV_PORT=(\d+)', text)
                    if found:
                        break
                    _require(process.poll() is None and time.monotonic() < deadline, 'Owned exploration host did not start')
                    time.sleep(.02)
                with DevClient(int(found[1]), timeout=30, journal=case / 'wire.jsonl') as client:
                    before = client.call('status')
                    route_client = _ReferenceClient(client) if self.reference else client
                    route = run_plan(route_client, plan)
                    _write(case / 'route.json', route)
                    _require(route['ok'], 'Input-only route failed')
                    status = client.call('status')
                    extra_evidence = self._memory(client,status,case)
                    client.call('quit')
                _require(process.wait(timeout=10) == 0, 'Owned exploration host faulted')
                return dict(checkpoint=checkpoints / 'child.pcec', capture=capture, final_report=stdout_path,
                    before=before, status=status, route_report=route, natural_quit=True,
                    evidence=dict(launch=case / 'launch.json', route=case / 'route.json',
                        wire=case / 'wire.jsonl', stdout=stdout_path, stderr=stderr_path,
                        imported_checkpoint=checkpoints / 'parent.pcec', **extra_evidence))
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait(timeout=5)


class _ReferenceClient:
    """Use the existing bounded reference_frames operation, no invented RPC."""
    def __init__(self, client):
        self.client = client

    @property
    def timeout(self):
        return self.client.timeout

    @timeout.setter
    def timeout(self, value):
        self.client.timeout = value

    def call(self, *args, **kwargs):
        return self.client.call(*args, **kwargs)

    def advance(self, frames):
        return self.client.advance(frames, reference=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--descriptor', required=True, type=Path)
    parser.add_argument('--build', required=True, type=Path)
    parser.add_argument('--seed', type=Path, help='Initialize a NEW frontier from an own-package checkpoint')
    parser.add_argument('--choices', type=Path, help='JSON list of explicit port/mask/frames objects')
    parser.add_argument('--max-cases', type=int, default=64)
    parser.add_argument('--max-depth', type=int, default=4)
    parser.add_argument('--max-frames', type=int, default=10000)
    parser.add_argument('--max-identities', type=int, default=65536)
    parser.add_argument('--case-seconds', type=float, default=30)
    parser.add_argument('--expand', choices=('novelty', 'all'), default='all')
    parser.add_argument('--recover-interrupted', action='store_true',
        help='Explicitly retry interrupted claims after the former owned host has been retired')
    args = parser.parse_args(argv)
    if args.seed is not None:
        _require(args.choices is not None, 'Initialization requires explicit --choices')
        initialize(args.directory, binding=package_binding(args.descriptor, args.build), seed_checkpoint=args.seed,
            choices=_json(args.choices), max_cases=args.max_cases, max_depth=args.max_depth,
            max_frames=args.max_frames, max_identities=args.max_identities,
            case_seconds=args.case_seconds, expand=args.expand)
    else:
        config = _json(args.directory / 'config.json')
        _require(package_binding(args.descriptor, args.build) == config['binding'], 'Resume selects another package')
    state = explore(args.directory, TCPRunner(args.descriptor, args.build), recover_interrupted=args.recover_interrupted)
    print(json.dumps(dict(status=state['status'], cases=state['claimed_cases'],
                         source_identities=len(state['coverage']), accepted_frames=state['accepted_frames']), indent=2))
    return 0 if state['status'] in ('complete', 'pending') else 2


if __name__ == '__main__':
    raise SystemExit(main())
