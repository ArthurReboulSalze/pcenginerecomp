"""Qualify one input route natively against its own interpreter reference.

A plan names a hybrid-tier preparation recipe with a bound input script, the
frames to check, and the checkpoint forks to repeat. Three phases each write
one exclusive receipt and refuse to start unless the previous phase passed
under the same plan and SDK source identity:

``baseline``
    Prepare and build the recipe, then run the whole route on the interpreter
    reference with an extended capture, saving a checkpoint at every boundary.
``native-build``
    Feed that capture back into a fresh consumer and build it.
``qualify``
    Run the route natively. It must retire no interpreted instruction and miss
    no guard, match the reference source-hit ledger, match every host status
    field at every boundary except the execution tier and its step counters,
    and match full WRAM and guest RGB at every endpoint. Then, for each fork,
    restore the native boundary checkpoint and run native, a native repeat and
    the interpreter: native and repeat checkpoints must be byte-identical, all
    three ledgers equal, and the typed native/interpreter comparison equal with
    only the four tier counters projected.

This qualifies one named route in this build. It is not whole-game coverage,
foreign-emulator synchronization or hardware accuracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

PLAN_FORMAT = 'pce-route-qualification-plan-1'
RECEIPT_FORMAT = 'pce-route-qualification-1'
PHASES = ('baseline', 'native-build', 'qualify')
TIER_FIELDS = frozenset({'execution_policy', 'native_steps', 'interpreter_steps'})
WRAM = 0x1F0000
MAX_BOUNDARIES = 64
MAX_FORKS = 8


class RouteError(ValueError):
    """The plan, a phase precondition or a qualification check failed."""


def _require(ok, message):
    if not ok:
        raise RouteError(message)


def _integer(value, low, high, name):
    _require(type(value) is int and low <= value <= high, f'{name} must be an integer in {low}..{high}')
    return value


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path, value):
    with Path(path).open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')


def load_plan(path):
    """Validate a plan; paths resolve against the plan's directory."""
    path = Path(path).absolute()
    raw = path.read_bytes()
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RouteError('Route plan is not valid JSON') from error
    _require(type(value) is dict, 'Route plan must be an object')
    allowed = {'format', 'schema', 'recipe', 'boundaries', 'endpoints', 'forks', 'step_frames', 'capture_limit', 'build'}
    _require(set(value) <= allowed and {'format', 'schema', 'recipe', 'boundaries'} <= set(value),
             'Route plan fields: format, schema, recipe, boundaries, optional endpoints/forks/step_frames/capture_limit/build')
    _require(value['format'] == PLAN_FORMAT and value['schema'] == 1, 'Unsupported route plan format/schema')
    _require(type(value['recipe']) is str and value['recipe'], 'Route plan recipe must be a path')
    boundaries = value['boundaries']
    _require(type(boundaries) is list and 1 <= len(boundaries) <= MAX_BOUNDARIES, 'Route plan needs 1..64 boundaries')
    for frame in boundaries:
        _integer(frame, 1, 10_000_000, 'boundary frame')
    _require(boundaries == sorted(set(boundaries)), 'Boundaries must be sorted and unique')
    endpoints = value.get('endpoints', [boundaries[-1]])
    _require(type(endpoints) is list and endpoints and set(endpoints) <= set(boundaries) and endpoints == sorted(set(endpoints)),
             'Endpoints must be sorted unique boundaries')
    forks = value.get('forks', [])
    _require(type(forks) is list and len(forks) <= MAX_FORKS, 'At most 8 forks')
    for fork in forks:
        _require(type(fork) is dict and set(fork) == {'seed', 'frames'}, 'Each fork needs seed and frames')
        _require(fork['seed'] in boundaries, 'A fork seed must be a boundary')
        _integer(fork['frames'], 1, 100_000, 'fork frames')
    _require(len({fork['seed'] for fork in forks}) == len(forks), 'Fork seeds must be unique')
    build = value.get('build', {})
    _require(type(build) is dict and set(build) <= {'generator', 'toolchain_root', 'cmake_args'}, 'Build options: generator, toolchain_root, cmake_args')
    _require(type(build.get('cmake_args', [])) is list and all(type(a) is str for a in build.get('cmake_args', [])), 'cmake_args must be strings')
    recipe = (path.parent/value['recipe']).resolve()
    _require(recipe.is_file(), 'Route plan recipe is missing')
    toolchain = build.get('toolchain_root')
    return dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), recipe=recipe, boundaries=boundaries,
                endpoints=endpoints, forks=forks, step_frames=_integer(value.get('step_frames', 600), 1, 600, 'step_frames'),
                capture_limit=_integer(value.get('capture_limit', 1048576), 1, 1048576, 'capture_limit'),
                generator=build.get('generator'), cmake_args=list(build.get('cmake_args', [])),
                toolchain_root=None if toolchain is None else (path.parent/toolchain).resolve())


def _check_recipe(plan):
    from . import prepare
    _, _, spec = prepare._recipe(plan['recipe'])
    _require(spec['runtime']['tier'] == 'hybrid', 'Route qualification requires a hybrid-tier recipe (reference and native in one package)')
    _require('input_script' in spec, 'Route qualification requires a bound input script')
    return spec


def _source():
    from . import prepare, project
    return project.source_identity(prepare.TOOL_ROOT)


def _phase_receipt(out, phase):
    return Path(out)/phase/'receipt.json'


def _previous(plan, out, phase, source):
    index = PHASES.index(phase)
    if index == 0:
        return None
    path = _phase_receipt(out, PHASES[index-1])
    _require(path.is_file(), f'{phase} requires the {PHASES[index-1]} receipt')
    receipt = json.loads(path.read_bytes())
    _require(receipt.get('passed') is True, f'{PHASES[index-1]} did not pass')
    _require(receipt.get('plan_sha256') == plan['sha256'], 'Route plan changed since the previous phase')
    _require(receipt.get('source') == source, 'SDK source changed since the previous phase; start a new output directory')
    return receipt


def _build(plan, descriptor, build_dir):
    from . import build_recovery
    return build_recovery.build(descriptor, build_dir, generator=plan['generator'], desktop=False,
                                cmake_args=plan['cmake_args'], toolchain_root=plan['toolchain_root'])


def _ledger(path):
    from . import capture
    raw, digest = capture.load_capture(path)
    _require(raw['complete'] and raw['dropped_instructions'] == raw['unreadable_instructions'] == 0, 'Capture is incomplete')
    ledger = {(r['pc'], tuple(r['mpr']), tuple(r['physical']), tuple(r['data'])): r['native_hits']+r['interpreted_hits']
              for r in raw['observations']}
    return raw, digest, ledger


def run_route(descriptor, build_dir, out, *, reference, goals, endpoints, step_frames, capture_limit, seed=None):
    """Run one host to each goal frame, checkpointing; capture endpoints."""
    from . import project
    from .host_session import owned_session
    out = Path(out); out.mkdir()
    checkpoints = out/'checkpoints'; checkpoints.mkdir()
    capture_path = out/'capture.jsonl'
    options = {}
    if seed is not None:
        shutil.copyfile(seed, checkpoints/'seed.pcec'); options['checkpoint_load'] = 'seed.pcec'
    launch = project.prepare_launch(descriptor, build_dir, dev_port=0, start_paused=True, checkpoint_dir=checkpoints,
        reference_enabled=True, code_capture=capture_path, capture_limit=capture_limit, capture_profile='extended', **options)
    _write(out/'launch.json', launch)
    report = dict(passed=False, reference=reference, goals=goals, endpoints=endpoints)
    start = time.monotonic()
    try:
        with owned_session(launch['command'], out, 'host') as client:
            initial = client.call('status'); report['initial_frame'] = initial['frame']
            for goal in goals:
                _require(goal > initial['frame'], 'Goal frame precedes the starting checkpoint')
                while (status := client.call('status'))['frame'] < goal:
                    client.advance(min(step_frames, goal-status['frame']), reference=reference)
                status = client.call('status')
                _require(status['frame'] == goal, f'Host overshot frame {goal}')
                saved = client.call('save_checkpoint', name=f'frame-{goal}.pcec')['checkpoint']
                record = dict(status=status, checkpoint=saved)
                if goal in endpoints:
                    meta, rgb = client.capture('guest'); ram = client.read_memory_block(WRAM, 8192)
                    (out/f'frame-{goal}.rgb').write_bytes(rgb); (out/f'frame-{goal}.wram').write_bytes(ram)
                    record.update(image=meta, rgb_sha256=hashlib.sha256(rgb).hexdigest(), wram_sha256=hashlib.sha256(ram).hexdigest())
                _write(out/f'boundary-{goal}.json', record)
            final = client.call('status')
        stdout = json.loads((out/'host.stdout').read_bytes())
        raw, digest, ledger = _ledger(capture_path)
        fresh = {k: final['host'][k]-initial['host'][k] for k in ('native_steps', 'interpreter_steps')}
        _require(raw['retired_instructions'] == sum(fresh.values()), 'Capture retirement count differs from host counters')
        if reference:
            _require(fresh['native_steps'] == 0 and fresh['interpreter_steps'] > 0, 'Reference run executed native code')
        else:
            _require(fresh['native_steps'] > 0 and fresh['interpreter_steps'] == 0 and stdout.get('guard_misses') == 0,
                     'Native run retired interpreted instructions or missed a guard')
        _require(stdout.get('stop') == 'dev_quit', 'Host did not exit naturally')
        report.update(passed=True, fresh=fresh, guard_misses=stdout.get('guard_misses'), source_identities=len(ledger),
                      capture_sha256=digest)
    finally:
        report['seconds'] = round(time.monotonic()-start, 3)
        _write(out/'receipt.json', report)
    return report


def status_differences(left, right):
    """Fields of two paused statuses that differ, ignoring only the execution tier."""
    differing = [name for name in ('frame', 'ticks') if left[name] != right[name]]
    if set(left['host']) != set(right['host']):
        return differing + ['host fields: ' + ', '.join(sorted(set(left['host']) ^ set(right['host'])))]
    return differing + sorted('host.'+k for k in left['host'] if k not in TIER_FIELDS and left['host'][k] != right['host'][k])


def _typed_compare(descriptor, build_dir, left, right, destination):
    """Inspection refuses output inside the SDK tree, so work in a temporary directory."""
    from . import checkpoint_inspection as typed
    with tempfile.TemporaryDirectory(prefix='pce-route-typed-') as temp:
        temp = Path(temp)
        for checkpoint, side in ((left, 'left'), (right, 'right')):
            typed.inspect_checkpoint(descriptor, build_dir, checkpoint, temp/side,
                                     expected_checkpoint_sha256=sha256(checkpoint), reference_enabled=True)
        result = typed.compare_checkpoint_inspections(temp/'left', temp/'right', temp/'compare',
            expected_left_receipt_sha256=sha256(temp/'left'/'receipt.json'),
            expected_right_receipt_sha256=sha256(temp/'right'/'receipt.json'), policy='tier-counters')
        shutil.copytree(temp, destination)
    _require(result['passed'] and result['equal'], 'Typed native/interpreter checkpoint comparison differs')
    return result


def baseline(plan, out, source):
    from . import prepare
    _check_recipe(plan)
    phase = Path(out)/'baseline'; phase.mkdir()
    descriptor = phase/'consumer'/'project.toml'
    prepared = prepare.prepare_project(plan['recipe'], phase/'consumer')
    built = _build(plan, descriptor, phase/'build')
    run = run_route(descriptor, phase/'build', phase/'reference', reference=True, goals=plan['boundaries'],
                    endpoints=plan['endpoints'], step_frames=plan['step_frames'], capture_limit=plan['capture_limit'])
    return dict(preparation=prepared, build=built, reference=run)


def native_build(plan, out, source):
    from . import feedback
    phase = Path(out)/'native-build'; phase.mkdir()
    fed = feedback.prepare_feedback(plan['recipe'], [Path(out)/'baseline'/'reference'/'capture.jsonl'], phase/'feedback')
    built = _build(plan, phase/'feedback'/'consumer'/'project.toml', phase/'build')
    return dict(feedback=fed, build=built)


def qualify(plan, out, source):
    out = Path(out); phase = out/'qualify'; phase.mkdir()
    descriptor = out/'native-build'/'feedback'/'consumer'/'project.toml'; build_dir = out/'native-build'/'build'
    reference = out/'baseline'/'reference'
    cold = run_route(descriptor, build_dir, phase/'cold-native', reference=False, goals=plan['boundaries'],
                     endpoints=plan['endpoints'], step_frames=plan['step_frames'], capture_limit=plan['capture_limit'])
    _require(_ledger(phase/'cold-native'/'capture.jsonl')[2] == _ledger(reference/'capture.jsonl')[2],
             'Native and reference source-hit ledgers differ')
    for frame in plan['boundaries']:
        left = json.loads((phase/'cold-native'/f'boundary-{frame}.json').read_bytes())['status']
        right = json.loads((reference/f'boundary-{frame}.json').read_bytes())['status']
        differing = status_differences(left, right)
        _require(not differing, f'Boundary {frame} differs: {", ".join(differing)}')
    for frame in plan['endpoints']:
        for suffix in ('rgb', 'wram'):
            _require((phase/'cold-native'/f'frame-{frame}.{suffix}').read_bytes() == (reference/f'frame-{frame}.{suffix}').read_bytes(),
                     f'Endpoint {suffix} differs at frame {frame}')
    forks = []
    for fork in plan['forks']:
        case = phase/f'fork-{fork["seed"]}'; case.mkdir()
        seed = phase/'cold-native'/'checkpoints'/f'frame-{fork["seed"]}.pcec'
        end = fork['seed']+fork['frames']
        runs = {role: run_route(descriptor, build_dir, case/role, reference=role == 'reference', goals=[end], endpoints=[end],
                                step_frames=plan['step_frames'], capture_limit=plan['capture_limit'], seed=seed)
                for role in ('native', 'repeat', 'reference')}
        files = {role: case/role/'checkpoints'/f'frame-{end}.pcec' for role in runs}
        _require(files['native'].read_bytes() == files['repeat'].read_bytes(), 'Native repeat checkpoint differs')
        ledgers = [_ledger(case/role/'capture.jsonl')[2] for role in runs]
        _require(ledgers[0] == ledgers[1] == ledgers[2], 'Fork source-hit ledgers differ')
        typed = _typed_compare(descriptor, build_dir, files['native'], files['reference'], case/'typed')
        forks.append(dict(seed=fork['seed'], frames=fork['frames'], runs=runs, native_sha256=sha256(files['native']),
                          projected_fields=typed.get('projected_fields'), typed_equal=True))
    return dict(cold_native=cold, forks=forks, scope='One named route in this build: zero interpreted instructions and guard '
                'misses, equal ledgers, equal host status at every boundary apart from the tier fields, equal endpoint '
                'WRAM/RGB, repeatable forks with equal typed state. Not whole-game coverage or foreign-emulator sync.')


def run_phase(plan_path, out, phase):
    plan = load_plan(plan_path)
    out = Path(out).absolute()
    _require(phase in PHASES, f'Unknown phase {phase}')
    source = _source()
    if phase == 'baseline':
        _require(not out.exists(), 'Route qualification output must be a new directory')
        out.mkdir()
        shutil.copyfile(plan['path'], out/'plan.json')
    else:
        _require(out.is_dir(), 'Route qualification output is missing')
        _require(sha256(out/'plan.json') == plan['sha256'], 'Route plan differs from the one this output started with')
    _previous(plan, out, phase, source)
    receipt = dict(format=RECEIPT_FORMAT, schema=1, phase=phase, passed=False, plan_sha256=plan['sha256'], source=source)
    start = time.monotonic()
    try:
        receipt['result'] = {'baseline': baseline, 'native-build': native_build, 'qualify': qualify}[phase](plan, out, source)
        _require(_source() == source, 'SDK source changed during the phase')
        receipt['passed'] = True
    except Exception as error:
        receipt['error'] = f'{type(error).__name__}: {error}'
        raise
    finally:
        receipt['seconds'] = round(time.monotonic()-start, 3)
        if (out/phase).is_dir():
            _write(_phase_receipt(out, phase), receipt)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcerecomp qualify-route', description=__doc__.split('\n\n')[0])
    parser.add_argument('plan', type=Path); parser.add_argument('output', type=Path)
    parser.add_argument('--phase', choices=PHASES + ('all',), default='all')
    args = parser.parse_args(argv)
    phases = PHASES if args.phase == 'all' else (args.phase,)
    try:
        for phase in phases:
            receipt = run_phase(args.plan, args.output, phase)
            print(json.dumps(dict(phase=phase, passed=receipt['passed'], seconds=receipt['seconds'])), flush=True)
    except (RouteError, ValueError, OSError) as error:
        print(json.dumps(dict(passed=False, error=str(error))), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
