"""Deterministic bounded input-only beam discovery over isolated branch backends.

Policy observations are consumer declarations, never title-specific knowledge.
Ranking is a search heuristic, not equivalence, executed coverage, or qualification.
"""
from __future__ import annotations

from dataclasses import dataclass
import copy
import hashlib
import json
import re
import time
from typing import Protocol

FORMAT = 'pce-beam-policy-1'
REPORT_FORMAT = 'pce-beam-report-1'
OPS = {'eq', 'ne', 'lt', 'le', 'gt', 'ge'}
OUTCOMES = {'completed', 'goal', 'invariant', 'terminal', 'fault', 'cap'}
# Score terms a novelty policy may rank by, mapped to backend novelty fields.
NOVELTY_TERMS = {'novel_identities': 'novel', 'distinct_identities': 'distinct'}


class BeamError(ValueError):
    pass


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'),
                       ensure_ascii=True, allow_nan=False) + '\n').encode('ascii')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _require(ok, message):
    if not ok:
        raise BeamError(message)


def _keys(value, required, optional=()):
    _require(type(value) is dict and set(required) <= set(value) and
             set(value) <= set(required) | set(optional), 'Unexpected object fields')


def _integer(value, low, high, name):
    _require(type(value) is int and low <= value <= high, name + ' outside integer bounds')
    return value


def _name(value):
    _require(type(value) is str and re.fullmatch('[A-Za-z][A-Za-z0-9_.-]{0,63}', value),
             'Invalid name')
    return value


def _binding(value):
    _keys(value, ('checkpoint_identity', 'seed_core_sha256'))
    for name, item in value.items():
        _name(name)
        _require(type(item) is str and re.fullmatch('[0-9a-f]{64}', item),
                 'Binding requires lowercase SHA256')


def validate_policy(value):
    """Validate data-only schema; return a detached canonical policy."""
    _keys(value, ('format', 'bindings', 'observations', 'actions', 'score',
                  'checks', 'limits'), ('novelty',))
    novelty = value.get('novelty', False)
    _require(type(novelty) is bool, 'novelty requires a boolean')
    _require(value['format'] == FORMAT, 'Unsupported beam policy')
    _binding(value['bindings'])
    observations = value['observations']
    _require(type(observations) is list and 1 <= len(observations) <= 32,
             'Expected 1..32 named observations')
    names = set()
    for item in observations:
        _keys(item, ('name', 'address', 'bytes'))
        _name(item['name'])
        _require(item['name'] not in names, 'Duplicate observation')
        _require(item['name'] not in NOVELTY_TERMS, 'Observation names may not reuse a novelty score term')
        names.add(item['name'])
        _require(type(item['bytes']) is int and item['bytes'] in (1, 2, 4),
                 'Observation width requires 1, 2 or 4 bytes')
        _integer(item['address'], 0, 0x200000 - item['bytes'], 'Physical observation address')
    _require(type(value['actions']) is list and 1 <= len(value['actions']) <= 64,
             'Expected 1..64 finite actions')
    action_names = set()
    for action in value['actions']:
        _keys(action, ('id', 'steps'))
        _name(action['id'])
        _require(action['id'] not in action_names, 'Duplicate action')
        action_names.add(action['id'])
        _require(type(action['steps']) is list and 1 <= len(action['steps']) <= 64,
                 'Expected 1..64 RLE steps')
        frames = 0
        for step in action['steps']:
            _keys(step, ('frames', 'masks'))
            frames += _integer(step['frames'], 1, 600, 'Step frames')
            _require(type(step['masks']) is list and len(step['masks']) == 5,
                     'Exactly five input masks required')
            for mask in step['masks']:
                _integer(mask, 0, 4095, 'Input mask')
        _require(frames <= 600, 'Action exceeds 600 frames')
    _require(type(value['score']) is list and 1 <= len(value['score']) <= 32,
             'Expected 1..32 lexicographic score terms')
    for item in value['score']:
        _keys(item, ('name', 'direction'))
        _require((item['name'] in names or novelty and item['name'] in NOVELTY_TERMS)
                 and item['direction'] in ('min', 'max'), 'Unknown score observation or direction')
    _keys(value['checks'], ('invariants', 'reject', 'terminal', 'goals'))
    for kind, predicates in value['checks'].items():
        _require(type(predicates) is list and len(predicates) <= 32,
                 'Expected at most 32 checks per kind')
        for item in predicates:
            _keys(item, ('name', 'op', 'value'))
            _require(item['name'] in names and item['op'] in OPS, 'Unknown check name/operator')
            _integer(item['value'], 0, 2**32 - 1, 'Unsigned predicate value')
    _require(sum(map(len, value['checks'].values())) <= 64, 'At most 64 predicates per policy')
    limits = value['limits']
    _keys(limits, ('width', 'depth', 'branches', 'frames', 'wall_ms',
                   'batch', 'instructions', 'ticks', 'branch_wall_ms'))
    for name, maximum in (('width', 16), ('depth', 1024), ('branches', 1_000_000),
                          ('frames', 100_000_000), ('wall_ms', 86_400_000), ('batch', 16),
                          ('instructions', 100_000_000), ('ticks', 2_000_000_000),
                          ('branch_wall_ms', 60_000)):
        _integer(limits[name], 1, maximum, name)
    return copy.deepcopy(value)


def predicate(item, observations):
    a, b = observations[item['name']], item['value']
    return {'eq': lambda: a == b, 'ne': lambda: a != b, 'lt': lambda: a < b,
            'le': lambda: a <= b, 'gt': lambda: a > b, 'ge': lambda: a >= b}[item['op']]()


def classify(checks, observations):
    if any(not predicate(p, observations) for p in checks['invariants']):
        return 'invariant'
    if any(predicate(p, observations) for p in checks['reject']):
        return 'reject'
    if any(predicate(p, observations) for p in checks['terminal']):
        return 'terminal'
    if checks['goals'] and all(predicate(p, observations) for p in checks['goals']):
        return 'goal'
    return 'completed'


class BranchBackend(Protocol):
    """Each returned endpoint is an immutable owned handle; seed is borrowed.

    evaluate must apply checks at initial and every settled completed frame.
    Each plan has a finite wall_ms bound. Exceptions must not mutate the seed.
    An implementation owns cleanup of endpoints created but not returned.
    """
    bindings: dict

    def evaluate(self, base_handle: str, plans: list[dict]) -> list[dict]: ...
    def release(self, handles: list[str]) -> None: ...


@dataclass
class _Node:
    handle: str
    lineage: tuple
    score: tuple
    work: dict
    record: int | None
    order: int


def _score(policy, observations, novelty=None):
    def value(name):
        if name in NOVELTY_TERMS and name not in observations:
            return novelty[NOVELTY_TERMS[name]]
        return observations[name]
    return tuple(value(s['name']) * (1 if s['direction'] == 'max' else -1)
                 for s in policy['score'])


def _work():
    return dict(native=0, interpreted=0, frames=0, ticks=0)


def _plus(a, b):
    return {key: a[key] + b[key] for key in a}


def _validate_result(result, policy, requested_frames):
    _keys(result, ('handle', 'outcome', 'observations', 'samples', 'work', 'detail'), ('evidence', 'novelty'))
    _require(('novelty' in result) == bool(policy.get('novelty')), 'Branch novelty presence differs from policy')
    if 'novelty' in result:
        _keys(result['novelty'], ('distinct', 'novel', 'unreadable', 'complete'))
        for name in ('distinct', 'novel', 'unreadable'):
            _integer(result['novelty'][name], 0, 2**64 - 1, 'Novelty ' + name)
        _require(result['novelty']['novel'] <= result['novelty']['distinct'] and
                 type(result['novelty']['complete']) is bool, 'Inconsistent branch novelty')
    if 'evidence' in result:
        _require(type(result['evidence']) is dict, 'Invalid backend evidence')
        canonical(result['evidence'])
    _require(result['handle'] is None or type(result['handle']) is str and result['handle'],
             'Invalid endpoint handle')
    _require(result['outcome'] in OUTCOMES, 'Invalid backend outcome')
    _require(type(result['detail']) is str and len(result['detail']) <= 4096, 'Invalid result detail')
    _keys(result['work'], _work())
    for name, count in result['work'].items():
        _integer(count, 0, 2**64 - 1, 'Fresh ' + name)
    _require(result['work']['frames'] <= requested_frames, 'Branch exceeded requested frames')
    _require(result['work']['native'] + result['work']['interpreted'] <= policy['limits']['instructions'],
             'Branch exceeded instruction limit')
    _require(result['work']['ticks'] <= policy['limits']['ticks'], 'Branch exceeded tick limit')
    names = {item['name']: item['bytes'] for item in policy['observations']}
    def values(observed):
        _keys(observed, names)
        for name, value in observed.items():
            _integer(value, 0, 2**(8 * names[name]) - 1, 'Observed ' + name)
    values(result['observations'])
    _require(type(result['samples']) is list and
             len(result['samples']) == result['work']['frames'] + 1,
             'Missing initial/per-frame observations')
    found = 'completed'
    for frame, sample in enumerate(result['samples']):
        _keys(sample, ('frame', 'observations'))
        _require(type(sample['frame']) is int and sample['frame'] == frame,
                 'Nonconsecutive per-frame observations')
        values(sample['observations'])
        outcome = classify(policy['checks'], sample['observations'])
        if found == 'completed' and outcome != 'completed':
            found = outcome
            _require(frame == len(result['samples']) - 1,
                     'Backend continued after per-frame stop')
    _require(result['samples'][-1]['observations'] == result['observations'],
             'Endpoint observations differ from final frame sample')
    if result['outcome'] in ('completed', 'goal', 'invariant', 'terminal'):
        expected = 'invariant' if found == 'reject' else found
        _require(result['outcome'] == expected, 'Backend outcome contradicts per-frame checks')
        if found == 'completed':
            _require(result['work']['frames'] == requested_frames, 'Incomplete successful branch')
    _require(result['outcome'] not in ('completed', 'goal') or result['handle'] is not None,
             'Successful candidate lacks endpoint')
    return found


def search(backend, seed_handle, policy, *, clock=time.monotonic):
    """Run width-ranked recursive search; release all generated endpoints on exit.

    A report preserves every returned candidate, including discarded/failing work.
    Imported work is deliberately absent: only backend fresh deltas are accepted.
    No semantic state deduplication or equality inference is performed.
    """
    policy = validate_policy(policy)
    _require(type(seed_handle) is str and seed_handle, 'Seed handle required')
    _require(backend.bindings == policy['bindings'], 'Backend source/profile bindings differ')
    start = clock()
    limit = policy['limits']
    report = dict(format=REPORT_FORMAT, policy_sha256=digest(policy), policy=copy.deepcopy(policy),
                  bindings=copy.deepcopy(policy['bindings']),
                  status='running', reason=None, qualified=False, equality_claim=False,
                  imported_work='excluded', executed_work=_work(), selected_work=_work(),
                  selected_actions=[], candidates=[], depths=[], failures=[], scheduled_frames=0,
                  accounting_complete=True, limits_reached=[])
    owned = set()
    frontier = [_Node(seed_handle, (), (), _work(), None, -1)]
    best = None
    stopped = False
    try:
        for depth in range(1, limit['depth'] + 1):
            children = []
            generated_count = 0
            depth_goals = []
            for parent in frontier:
                actions = policy['actions']
                offset = 0
                while offset < len(actions):
                    remaining_ms = limit['wall_ms'] - int((clock() - start) * 1000)
                    if remaining_ms <= 0:
                        report['status'], report['reason'], stopped = 'cap', 'wall_ms', True
                        break
                    plans = []
                    for action in actions[offset:offset + min(limit['batch'], remaining_ms)]:
                        if len(report['candidates']) + len(plans) >= limit['branches']:
                            report['status'], report['reason'], stopped = 'cap', 'branches', True
                            break
                        frames = sum(step['frames'] for step in action['steps'])
                        if report['scheduled_frames'] + frames > limit['frames']:
                            report['status'], report['reason'], stopped = 'cap', 'frames', True
                            break
                        plans.append(dict(id=action['id'], steps=copy.deepcopy(action['steps']),
                            observations=copy.deepcopy(policy['observations']), checks=copy.deepcopy(policy['checks']),
                            limits=dict(instructions=limit['instructions'], ticks=limit['ticks'],
                                        wall_ms=min(remaining_ms, limit['branch_wall_ms']))))
                        report['scheduled_frames'] += frames
                    if plans:
                        # The sum of sequential branch deadlines fits this operation's remaining wall budget.
                        per_plan_ms = max(1, min(remaining_ms, 60_000) // len(plans))
                        for plan in plans:
                            plan['limits']['wall_ms'] = min(plan['limits']['wall_ms'], per_plan_ms)
                        report['inflight_batch'] = dict(parent=parent.record, plans=copy.deepcopy(plans))
                        results = backend.evaluate(parent.handle, plans)
                        report.setdefault('batches', []).append(dict(parent=parent.record, plans=copy.deepcopy(plans),
                                                                   results=copy.deepcopy(results)))
                        _require(type(results) is list and len(results) == len(plans),
                                 'Backend returned incomplete batch')
                        # Register returned ownership before checking any individual result.
                        reused = False
                        for result in results:
                            if type(result) is dict and type(result.get('handle')) is str:
                                handle = result['handle']
                                reused = reused or handle == seed_handle or handle in owned
                                if handle != seed_handle:
                                    owned.add(handle)
                        _require(not reused, 'Backend reused immutable endpoint handle')
                        for plan, result in zip(plans, results):
                            frame_count = sum(step['frames'] for step in plan['steps'])
                            classification = _validate_result(result, policy, frame_count)
                            index = len(report['candidates'])
                            lineage = parent.lineage + (plan['id'],)
                            score = _score(policy, result['observations'], result.get('novelty'))
                            report['executed_work'] = _plus(report['executed_work'], result['work'])
                            record = dict(index=index, depth=depth, parent=parent.record,
                                          action=plan['id'], lineage=list(lineage), score=list(score),
                                          result=copy.deepcopy(result), classification=classification)
                            report['candidates'].append(record)
                            if result['outcome'] in ('fault', 'cap'):
                                report['failures'].append(dict(candidate=index, outcome=result['outcome'],
                                                               detail=result['detail']))
                            elif classification in ('completed', 'goal'):
                                node = _Node(result['handle'], lineage, score,
                                             _plus(parent.work, result['work']), index, index)
                                children.append(node)
                                generated_count += 1
                                if classification == 'goal':
                                    depth_goals.append(node)
                        # Prune each batch, not only each depth: keep handle use bounded.
                        children.sort(key=lambda node: (tuple(-x for x in node.score), node.order))
                        children = children[:limit['width']]
                        protected = {node.handle for node in frontier} | {node.handle for node in children}
                        discard_now = sorted(owned - protected)
                        if discard_now:
                            backend.release(discard_now)
                            owned.difference_update(discard_now)
                        report.pop('inflight_batch', None)
                        report['batches'][-1] = dict(parent=parent.record, count=len(plans),
                                                     first_candidate=len(report['candidates']) - len(plans))
                    offset += len(plans)
                    if stopped or not plans:
                        break
                if parent.handle in owned:
                    backend.release([parent.handle])
                    owned.remove(parent.handle)
                if stopped:
                    break
            if stopped:
                report['limits_reached'].append(report['reason'])
            children.sort(key=lambda node: (tuple(-x for x in node.score), node.order))
            retained = children[:limit['width']]
            report['depths'].append(dict(depth=depth, retained=[node.record for node in retained],
                                         generated=generated_count))
            if depth_goals:
                depth_goals.sort(key=lambda node: (tuple(-x for x in node.score), node.order))
                best = depth_goals[0]
                report['status'], report['reason'] = 'goal', 'sampled_goal'
                stopped = True
            elif retained:
                best = retained[0]
            keep = {node.handle for node in retained}
            discarded = sorted(owned - keep)
            if discarded:
                backend.release(discarded)
                owned.difference_update(discarded)
            frontier = retained
            if stopped:
                break
            if not frontier:
                report['status'], report['reason'] = 'exhausted', 'no_admissible_candidates'
                break
        else:
            report['status'], report['reason'] = 'cap', 'depth'
        if best is not None:
            report['selected_actions'] = list(best.lineage)
            report['selected_work'] = best.work
            report['selected_candidate'] = best.record
            by_id = {action['id']: action for action in policy['actions']}
            report['forward_plan'] = [copy.deepcopy(by_id[name]) for name in best.lineage]
    except Exception as error:
        raw_batch = getattr(error, 'raw_branch_batch', None)
        if raw_batch is not None:
            try:
                encoded = canonical(raw_batch)
                _require(len(encoded) <= 4 * 1024 * 1024, 'Failed batch evidence exceeds four MiB')
                report.setdefault('failed_branch_batches', []).append(dict(
                    diagnostic_only=True, accepted_work=False, raw_batch=json.loads(encoded)))
            except Exception as evidence_error:
                report['failed_batch_evidence_error'] = type(evidence_error).__name__ + ': ' + str(evidence_error)
        cleanup_failures = getattr(error, 'cleanup_failures', None)
        if cleanup_failures:
            report['backend_cleanup_failures'] = copy.deepcopy(cleanup_failures)
        evidence_error = getattr(error, 'raw_branch_batch_error', None)
        if evidence_error:
            report['failed_batch_evidence_error'] = evidence_error
        report['status'], report['reason'] = 'backend_failure', type(error).__name__ + ': ' + str(error)
        report['failures'].append(dict(candidate=None, outcome='backend_failure', detail=report['reason']))
        report['unaccounted_work_possible'] = True
        report['accounting_complete'] = False
    finally:
        if owned:
            try:
                backend.release(sorted(owned))
            except Exception as error:
                report['failures'].append(dict(candidate=None, outcome='cleanup_failure',
                                               detail=type(error).__name__ + ': ' + str(error)))
                report['status'], report['reason'] = 'backend_failure', 'endpoint_cleanup_failed'
        report['elapsed_ms'] = max(0, int((clock() - start) * 1000))
        if report['elapsed_ms'] > limit['wall_ms'] and 'wall_ms' not in report['limits_reached']:
            report['limits_reached'].append('wall_ms')
        if report['status'] == 'cap' and report['reason'] not in report['limits_reached']:
            report['limits_reached'].append(report['reason'])
    return report
