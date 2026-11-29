"""Run bounded goal-directed beam discovery against an opted-in paused headless host.

The host remains paused; speculative candidates are isolated clones. A selected
input plan still needs ordinary forward native/reference/repeat qualification.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from pcerecomp import beam_search as beam

MAX_POLICY_BYTES = 1024 * 1024


def load_policy(path):
    path = Path(path)
    if path.stat().st_size > MAX_POLICY_BYTES:
        raise beam.BeamError('Policy exceeds one MiB')
    raw = path.read_bytes()
    if len(raw) > MAX_POLICY_BYTES:
        raise beam.BeamError('Policy grew beyond one MiB')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise beam.BeamError('Duplicate policy field')
            result[key] = value
        return result
    def constant(_):
        raise beam.BeamError('Nonfinite policy number')
    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise beam.BeamError('Malformed policy JSON') from error
    return beam.validate_policy(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path,
                        help='Exclusive new canonical JSON report; never overwrites existing proof')
    parser.add_argument('--reference', action='store_true')
    parser.add_argument('--timeout', type=float, default=90,
                        help='Socket timeout; must exceed a batch execution deadline')
    args = parser.parse_args(argv)
    policy = load_policy(args.policy)
    if not 1 <= args.port <= 65535:
        raise beam.BeamError('Invalid TCP port')
    if not 65 <= args.timeout <= 600:
        raise beam.BeamError('Timeout requires finite 65..600 seconds')
    # Claim output before making any request; a failure remains a failed receipt.
    with args.output.open('xb') as output:
        backend = None
        seed = None
        report = None
        try:
            from scripts.dev_client import DevClient
            from scripts.dev_branches import TCPBranchBackend
            with DevClient(args.port, timeout=args.timeout) as client:
                backend = TCPBranchBackend(client, bindings=policy['bindings'], reference=args.reference,
                                           **({'novelty': True} if policy.get('novelty') else {}))
                try:
                    seed = backend.seed()
                    if backend.bindings != policy['bindings']:
                        raise beam.BeamError('Actual host/seed source bindings differ from policy')
                    report = beam.search(backend, seed, policy)
                finally:
                    if backend is not None and hasattr(backend, 'close'):
                        backend.close()
                    elif seed is not None:
                        backend.release([seed])
        except Exception as error:
            if report is None:
                report = dict(format=beam.REPORT_FORMAT, policy_sha256=beam.digest(policy),
                              bindings=policy['bindings'], status='backend_failure',
                              qualified=False, equality_claim=False, accounting_complete=False,
                              unaccounted_work_possible=True, failures=[])
            report['status'] = 'backend_failure'
            report['reason'] = type(error).__name__ + ': ' + str(error)
            report['failures'].append(dict(candidate=None, outcome='controller_failure', detail=report['reason']))
        report['reference_requested'] = args.reference
        output.write(beam.canonical(report))
        output.flush()
        os.fsync(output.fileno())
    print(json.dumps(dict(status=report['status'], reason=report.get('reason'),
                          candidates=len(report.get('candidates', [])), qualified=False)))
    return 2 if report['status'] == 'backend_failure' else 0


if __name__ == '__main__':
    raise SystemExit(main())
