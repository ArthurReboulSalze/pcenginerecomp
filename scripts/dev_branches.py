"""Strict adapter for opt-in paused, isolated CORE branch evaluation.

Handles exist only in one live process. They cannot restore or replace its guest.
Use a fresh ordinary replay to qualify a selected input sequence.
"""
from __future__ import annotations

import re
import struct
import json

try:
    from scripts.dev_client import DevError
except ModuleNotFoundError:
    from dev_client import DevError

OPS = dict(eq=0, ne=1, lt=2, le=3, gt=4, ge=5)
CAPS = {'step_limit', 'tick_limit', 'wall_limit', 'report_limit'}
RESULT_FIELDS = {'stop', 'detail', 'handle', 'core_sha256', 'initial_frame',
    'initial_ticks', 'fresh_ticks', 'advanced_frames', 'imported_native',
    'imported_interpreted', 'fresh_native', 'fresh_interpreted',
    'fresh_guard_misses', 'drained_pcm_frames', 'drained_pcm_hash', 'samples'}
MAX_RAW_BATCH_BYTES = 4 * 1024 * 1024


def bounded_raw_batch(value):
    """Detach diagnostic evidence without accepting unbounded/invalid JSON."""
    chunks, size = [], 0
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    for chunk in encoder.iterencode(value):
        size += len(chunk)
        require(size <= MAX_RAW_BATCH_BYTES, 'Diagnostic batch exceeds four MiB')
        chunks.append(chunk)
    return json.loads(''.join(chunks))


class BranchBatchError(DevError):
    """Failed conversion; raw rows are diagnostic only, never accepted work."""
    def __init__(self, message, *, raw_branch_batch=None, cleanup_failures=()):
        super().__init__(message)
        self.raw_branch_batch = None
        self.raw_branch_batch_error = None
        if raw_branch_batch is not None:
            try:
                self.raw_branch_batch = bounded_raw_batch(raw_branch_batch)
            except Exception as evidence_error:
                self.raw_branch_batch_error = type(evidence_error).__name__ + ': ' + str(evidence_error)
        self.cleanup_failures = list(cleanup_failures)


def require(condition, message):
    if not condition:
        raise DevError(message)


def integer(value, low, high, label):
    require(type(value) is int and low <= value <= high, 'Invalid branch ' + label)
    return value


def sha(value):
    require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value),
            'Invalid branch SHA256')
    return value


def encode_plans(plans, *, reference=False, novelty=False):
    """Encode one bounded K-candidate request, without arbitrary JSON execution.

    ``novelty`` selects PBR2, which asks the host to count each candidate's
    executed source identities and those new to this branch session.
    """
    require(type(reference) is bool, 'Branch reference selection requires boolean')
    require(type(novelty) is bool, 'Branch novelty selection requires boolean')
    require(type(plans) is list and 1 <= len(plans) <= 32, 'Expected 1..32 branches')
    first = plans[0]
    observations, checks, limits = first['observations'], first['checks'], first['limits']
    require(1 <= len(observations) <= 32, 'Expected 1..32 branch observations')
    names = [o['name'] for o in observations]
    require(len(set(names)) == len(names), 'Duplicate branch observation')
    require(set(checks) == {'invariants', 'reject', 'terminal', 'goals'}, 'Invalid branch checks')
    require(sum(map(len, checks.values())) <= 64, 'Too many branch predicates')
    for p in plans:
        require(p['observations'] == observations and p['checks'] == checks,
                'One branch batch requires identical observers/checks')
        require(p['limits']['instructions'] == limits['instructions'] and
                p['limits']['ticks'] == limits['ticks'], 'Branch bounds differ')
    wall = sum(integer(p['limits']['wall_ms'], 1, 60000, 'wall deadline') for p in plans)
    integer(wall, 1, 60000, 'batch wall deadline')
    frame_bound = max(sum(s['frames'] for s in p['steps']) for p in plans)
    integer(frame_bound, 1, 600, 'frame bound')
    packet = bytearray(b'PBR2' if novelty else b'PBR1')
    packet.extend(struct.pack('<7BQQIII', 2 if reference else 1, len(plans), len(observations),
        len(checks['invariants']), len(checks['goals']), len(checks['reject']), len(checks['terminal']),
        integer(limits['instructions'], 1, 100000000, 'instruction bound'),
        integer(limits['ticks'], 1, 2000000000, 'tick bound'), frame_bound, wall, 1048576))
    for o in observations:
        width = integer(o['bytes'], 1, 4, 'observation width')
        require(width in (1, 2, 4), 'Branch observation width must be 1, 2 or 4')
        packet.extend(struct.pack('<IB', integer(o['address'], 0, 0x200000-width, 'address'), width))
    for kind in ('invariants', 'reject', 'terminal', 'goals'):
        for p in checks[kind]:
            require(p['name'] in names and p['op'] in OPS, 'Unknown branch predicate')
            packet.extend(struct.pack('<HBQ', names.index(p['name']), OPS[p['op']],
                integer(p['value'], 0, 2**32-1, 'predicate value')))
    for p in plans:
        require(type(p['steps']) is list and 1 <= len(p['steps']) <= 64, 'Invalid branch runs')
        packet.extend(struct.pack('<BI', len(p['steps']), p['limits']['wall_ms']))
        for step in p['steps']:
            require(type(step['masks']) is list and len(step['masks']) == 5, 'Five masks required')
            packet.extend(struct.pack('<I5H', integer(step['frames'], 1, 600, 'run frames'),
                *(integer(m, 0, 4095, 'button mask') for m in step['masks'])))
    require(len(packet) <= 3000 + novelty, 'Branch payload exceeds 3000 bytes; reduce batch/run counts')
    return packet.hex()


class TCPBranchBackend:
    """A sole controller owns this client's process-local seed and child handles."""
    def __init__(self, client, *, bindings, reference=False, novelty=False):
        require(type(bindings) is dict and set(bindings) == {'checkpoint_identity', 'seed_core_sha256'},
                'Branch policy needs checkpoint_identity and seed_core_sha256')
        for value in bindings.values():
            sha(value)
        require(type(reference) is bool, 'Branch reference selection requires boolean')
        require(type(novelty) is bool, 'Branch novelty selection requires boolean')
        self.client, self.reference, self.novelty = client, reference, novelty
        self._expected = dict(bindings)
        self.bindings = {}
        self.session = None
        self.handles = set()
        # Bind immediately; the seed is borrowed by search and explicitly released by its caller.
        self._seed = self._seed_request()

    def _reply(self, command, **args):
        envelope = self.client.call(command, **args)
        data = envelope.get('branch')
        try:
            require(type(data) is dict, 'Missing branch response')
            require(type(data.get('schema')) is int and data['schema'] == 1, 'Invalid branch schema')
            require(type(data.get('session')) is str and 1 <= len(data['session']) <= 128,
                    'Invalid branch session')
            if self.session is not None:
                require(data['session'] == self.session, 'Branch process/session changed')
        except Exception as error:
            if command == 'branch_batch':
                raise BranchBatchError(str(error), raw_branch_batch=data) from error
            raise
        return data

    def _handle(self, handle):
        require(type(handle) is str and re.fullmatch('[A-Za-z0-9_.:-]{1,160}', handle),
                'Invalid branch handle')
        return handle

    def _seed_request(self):
        data = self._reply('branch_seed')
        handle = self._handle(data.get('handle'))
        self.session = data['session']
        self.handles.add(handle)
        try:
            actual = dict(checkpoint_identity=sha(data.get('checkpoint_identity')),
                          seed_core_sha256=sha(data.get('core_sha256')))
            require(actual == self._expected, 'Paused branch source/seed differs from policy bindings')
        except Exception:
            self.release([handle])
            raise
        self.bindings = actual
        return handle

    def seed(self):
        require(self._seed in self.handles, 'Branch seed was released')
        return self._seed

    def evaluate(self, base_handle, plans):
        require(base_handle in self.handles, 'Unknown branch base')
        payload = encode_plans(plans, reference=self.reference, novelty=self.novelty)
        # Avoid the ordinary30s client default interrupting a bounded60s batch.
        require(self.client.timeout >= 65, 'Branch client timeout must be at least 65 seconds')
        data = self._reply('branch_batch', handle=base_handle, payload=payload)
        created = []
        try:
            require(sha(data.get('checkpoint_identity')) == self.bindings['checkpoint_identity'],
                    'Branch source identity changed')
            rows = data.get('results')
            require(type(rows) is list, 'Incomplete branch batch')
            # First collect every individually recognizable NEW handle, even
            # when an earlier malformed row will later reject the entire batch.
            for row in rows:
                if type(row) is dict and type(row.get('handle')) is str and re.fullmatch('[A-Za-z0-9_.:-]{1,160}', row['handle']):
                    h = row['handle']
                    if h not in self.handles and h not in created:
                        created.append(h)
            require(len(rows) == len(plans), 'Incomplete branch batch')
            returned = []
            for row in rows:
                require(type(row) is dict, 'Invalid branch result')
                if row.get('handle') is not None:
                    h = self._handle(row['handle'])
                    require(h not in self.handles and h not in returned, 'Branch reused a handle')
                    returned.append(h)
            converted = [self._result(row, plan) for row, plan in zip(rows, plans)]
        except Exception as error:
            self.handles.update(created)
            cleanup_failures = []
            try:
                self.release(created)
            except Exception as cleanup:
                cleanup_failures.append(type(cleanup).__name__ + ': ' + str(cleanup))
            raise BranchBatchError(type(error).__name__ + ': ' + str(error),
                raw_branch_batch=data, cleanup_failures=cleanup_failures) from error
        self.handles.update(created)
        return converted

    def _result(self, row, plan):
        require(set(row) == RESULT_FIELDS | ({'novelty'} if self.novelty else set()), 'Unexpected branch result fields')
        novelty = None
        if self.novelty:
            novelty = row['novelty']
            require(type(novelty) is dict and set(novelty) == {'distinct', 'novel', 'unreadable', 'complete'},
                    'Invalid branch novelty')
            for name in ('distinct', 'novel', 'unreadable'):
                integer(novelty[name], 0, 2**64-1, 'novelty '+name)
            require(novelty['novel'] <= novelty['distinct'] and type(novelty['complete']) is bool,
                    'Inconsistent branch novelty')
        for name in RESULT_FIELDS - {'stop', 'detail', 'handle', 'core_sha256', 'samples'}:
            integer(row[name], 0, 2**64-1, name)
        if row['handle'] is not None:
            sha(row['core_sha256'])
        else:
            require(row['core_sha256'] is None, 'Unowned branch digest')
        require(type(row['detail']) is str and len(row['detail']) <= 4096, 'Invalid branch detail')
        require(row['fresh_guard_misses'] == 0, 'Branch had native guard misses')
        require(not self.reference or row['fresh_native'] == 0,
                'Interpreter branch reported fresh native execution')
        require(row['fresh_ticks'] <= plan['limits']['ticks'],
                'Branch crossed indivisible tick limit; retain diagnostic raw work only')
        stop = row['stop']
        require(stop in {'complete', 'goal', 'invariant', 'rejected', 'terminal',
                         'skipped_frame', 'execution_failure', 'fault'} | CAPS,
                'Unknown branch outcome')
        outcome = {'complete': 'completed', 'rejected': 'invariant'}.get(stop, stop)
        if stop in CAPS:
            outcome = 'cap'
        elif stop in ('skipped_frame', 'execution_failure'):
            outcome = 'fault'
        observations = plan['observations']
        samples = []
        require(type(row['samples']) is list and len(row['samples']) == row['advanced_frames']+1,
                'Branch lacks initial or per-frame checks')
        last_ticks = row['initial_ticks']
        for index, sample in enumerate(row['samples']):
            require(type(sample) is dict and set(sample) == {'frame', 'ticks', 'values'}, 'Invalid branch sample')
            require(type(sample['frame']) is int and sample['frame'] == row['initial_frame']+index,
                    'Nonconsecutive branch frames')
            integer(sample['ticks'], last_ticks, row['initial_ticks']+row['fresh_ticks'], 'sample ticks')
            if index == 0:
                require(sample['ticks'] == row['initial_ticks'], 'Initial branch sample tick differs')
            last_ticks = sample['ticks']
            require(type(sample['values']) is list and len(sample['values']) == len(observations),
                    'Missing branch observation values')
            values = {o['name']: integer(v, 0, 2**(8*o['bytes'])-1, 'observation')
                      for o, v in zip(observations, sample['values'])}
            samples.append(dict(frame=index, observations=values))
        require(samples, 'Branch has no initial observation')
        extra = {} if novelty is None else dict(novelty=dict(novelty))
        return dict(handle=row['handle'], outcome=outcome, observations=samples[-1]['observations'], **extra,
                    samples=samples, work=dict(native=row['fresh_native'],
                        interpreted=row['fresh_interpreted'], frames=row['advanced_frames'],
                        ticks=row['fresh_ticks']), detail=row['detail'],
                    evidence={key: row[key] for key in RESULT_FIELDS - {'samples', 'detail', 'handle'}})

    def release(self, handles):
        require(type(handles) is list and len(set(handles)) == len(handles), 'Invalid branch releases')
        require(all(handle in self.handles for handle in handles), 'Cannot release unowned branch handle')
        errors = []
        for handle in handles:
            try:
                data = self._reply('branch_drop', handle=handle)
                require(data.get('dropped') == handle, 'Branch release acknowledgement differs')
                self.handles.remove(handle)
            except Exception as error:
                errors.append(type(error).__name__ + ': ' + str(error))
        if errors:
            raise DevError('Branch cleanup failed: ' + '; '.join(errors))

    def close(self):
        """Attempt every still-known endpoint even after an earlier batch error."""
        self.release(sorted(self.handles))
