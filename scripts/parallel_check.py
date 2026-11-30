"""Parallel, fail-fast execution of the same suites check.py runs serially.

Every Python test module and every native suite is one job. Jobs that catch
cheap structural mistakes run first; the rest run longest-first using the
durations recorded by the previous run. The first failure stops new jobs from
starting (running jobs finish). Each job writes its own log, and the names of
failed jobs are kept so ``--rerun-failed`` runs only those.
"""
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from pathlib import Path
import json
import re
import subprocess
import sys
import time

# Structural checks that fail on one-line mistakes: suite counts, reviewed
# source and emitter hashes, catalogue contracts and CLI wiring.
QUICK = ('test_check_cli', 'test_reviewed_sources', 'test_native_catalog', 'test_cli', 'test_abi')
# Modules that compile consumers carry their own build deadlines. Running too
# many at once on a small machine makes those builds miss them, so at most
# heavy_jobs compile-heavy modules run concurrently; light jobs fill the rest.
HEAVY_PATTERN = re.compile(r"'--build'|\"--build\"|project\.build\(|build_recovery\.build\(|cmake_args|PCE_TEST_CMAKE_CACHE")
DURATIONS = 'check-durations.json'
FAILED = 'check-failed.json'
LOGS = 'check-logs'


def python_jobs(root):
    return {path.stem: [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', path.name]
            for path in sorted((root/'tests').glob('test_*.py'))}


def heavy_modules(root):
    return {path.stem for path in (root/'tests').glob('test_*.py')
            if HEAVY_PATTERN.search(path.read_text(encoding='utf-8', errors='replace'))}


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _order(names, durations):
    quick = [name for name in names if name in QUICK]
    rest = sorted((name for name in names if name not in QUICK),
                  key=lambda name: (-durations.get(name, float('inf')), name))
    return quick, rest


def _tail(path, lines=40):
    try:
        return '\n'.join(path.read_text(encoding='utf-8', errors='replace').splitlines()[-lines:])
    except OSError:
        return '(no log)'


def run(root, build, environment, native, *, jobs, python_timeout, rerun_failed=False, keep_going=False,
        heavy_jobs=None, out=sys.stdout):
    """native: ordered list of (name, command, env-or-None). Returns the process exit code."""
    root, build = Path(root), Path(build).resolve()
    heavy_jobs = max(1, jobs // 4) if heavy_jobs is None else heavy_jobs
    heavy = heavy_modules(root)
    commands = {name: (command, environment, python_timeout) for name, command in python_jobs(root).items()}
    for name, command, env in native:
        commands[name] = (command, env, 60)
    state = build/FAILED
    if rerun_failed:
        failed = _read(state, None)
        if type(failed) is not list or not failed or not set(failed) <= commands.keys():
            print(f'No rerunnable failures recorded in {state}; run the full check first.', file=out)
            return 2
        commands = {name: commands[name] for name in failed}
    logs = build/LOGS
    logs.mkdir(parents=True, exist_ok=True)
    durations = _read(build/DURATIONS, {})
    quick, rest = _order(list(commands), durations if type(durations) is dict else {})
    started = time.monotonic()
    deadline = started + python_timeout
    results = {}

    def execute(name):
        command, env, limit = commands[name]
        log = logs/(name + '.log')
        begin = time.monotonic()
        remaining = max(1.0, min(limit, deadline - begin))
        with log.open('w', encoding='utf-8', errors='replace') as stream:
            try:
                code = subprocess.run(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=remaining).returncode
            except subprocess.TimeoutExpired:
                stream.write(f'\n[parallel_check] timed out after {remaining:.0f} s\n')
                code = 'timeout'
            except OSError as error:  # A missing or unrunnable test binary is a failed job, not a crash.
                stream.write(f'[parallel_check] cannot start {command[0]}: {error}\n'
                             'Build every target first (cmake --build BUILD).\n')
                code = 'missing'
        return name, code, time.monotonic() - begin

    def phase(names):
        pending = list(names)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            running = {}
            while pending or running:
                while pending and len(running) < jobs and (keep_going or not any(r[0] != 0 for r in results.values())):
                    busy = sum(name in heavy for name in running.values())
                    choice = next((name for name in pending if name not in heavy or busy < heavy_jobs), None)
                    if choice is None:
                        break  # Only heavy jobs remain and their slots are full.
                    pending.remove(choice)
                    running[pool.submit(execute, choice)] = choice
                if not running:
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    name, code, seconds = future.result()
                    del running[future]
                    results[name] = (code, seconds)
                    mark = 'ok' if code == 0 else 'FAILED'
                    print(f'[{len(results)}/{len(commands)}] {mark} {name} ({seconds:.1f} s)', file=out, flush=True)
            return pending

    skipped = phase(quick)
    if not any(r[0] != 0 for r in results.values()) or keep_going:
        skipped += phase(rest)
    else:
        skipped += rest
    recorded = durations if type(durations) is dict else {}
    recorded.update({name: round(seconds, 2) for name, (code, seconds) in results.items() if code == 0})
    (build/DURATIONS).write_text(json.dumps(recorded, indent=1, sort_keys=True), encoding='utf-8')
    failed = sorted(name for name, (code, _) in results.items() if code != 0)
    tests = 0
    for name in results:
        if name in python_jobs(root):
            match = re.search(r'^Ran (\d+) tests?', (logs/(name + '.log')).read_text(encoding='utf-8', errors='replace'), re.M)
            tests += int(match.group(1)) if match else 0
    wall = time.monotonic() - started
    if failed:
        state.write_text(json.dumps(failed + [name for name in skipped if name not in failed]), encoding='utf-8')
        print(f'\n{len(failed)} failed, {len(results) - len(failed)} passed, {len(skipped)} not started; '
              f'{tests} Python tests ran; {wall:.0f} s wall.', file=out)
        for name in failed:
            print(f'\n=== {name} (log: {logs/(name + ".log")})\n{_tail(logs/(name + ".log"))}', file=out)
        print(f'\nFix, then rerun only these with: python scripts/check.py --build {build} --jobs {jobs} --rerun-failed', file=out)
        return 1
    state.unlink(missing_ok=True)
    print(f'\nAll {len(results)} jobs passed; {tests} Python tests ran; {wall:.0f} s wall with {jobs} workers.', file=out)
    return 0
