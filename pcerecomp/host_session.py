"""One owned, paused headless host attached over its development TCP port.

The caller supplies an argv from ``project.prepare_launch(..., dev_port=0,
start_paused=True)``. Standard output and error are kept as exclusive files in
the caller's evidence directory. The host must announce its port, accept a
``quit`` and exit with status 0; anything else raises and the process is
retired. This launches nothing the caller did not prepare and never attaches to
another controller's guest.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import time

OFFSCREEN = dict(SDL_VIDEODRIVER='dummy', SDL_RENDER_DRIVER='software', SDL_AUDIODRIVER='dummy')


def offscreen_environment(base=None):
    """The caller's environment with SDL forced to dummy/software drivers."""
    return dict(os.environ if base is None else base, **OFFSCREEN)


def _wait_for_port(process, stderr_path, label, timeout):
    deadline = time.monotonic() + timeout
    while True:
        text = Path(stderr_path).read_text(encoding='utf-8', errors='replace')
        match = re.search(r'PCE_DEV_PORT=(\d+)', text)
        if match:
            return int(match[1])
        if process.poll() is not None or time.monotonic() >= deadline:
            raise ValueError(f'{label} host did not start: {text[-1000:]}')
        time.sleep(0.02)


@contextmanager
def owned_process(argv, stdout, stderr, stderr_path, *, label, evidence=None, environment=None,
                  start_timeout=30, offscreen=True):
    """Start one owned host, journal it, yield ``(process, port)``, then retire it.

    ``stdout``/``stderr`` are open binary files the caller owns and names, so each
    caller keeps its own evidence layout. The port is read from the host's
    ``PCE_DEV_PORT=`` announcement. On leaving, a still-running process is
    terminated, then killed after five seconds; the journal records which.
    """
    from .process_journal import tracked
    base = os.environ if environment is None else environment
    started = time.monotonic()
    process = subprocess.Popen([str(part) for part in argv], env=offscreen_environment(base) if offscreen else dict(base),
                               stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    with tracked(process, label=label, executable=argv[0], evidence=evidence) as exit_record:
        try:
            yield process, _wait_for_port(process, stderr_path, label, start_timeout)
        finally:
            if process.poll() is None:
                exit_record['ended_by'] = 'owner-terminate'
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    exit_record['ended_by'] = 'owner-kill'
                    process.kill()
                    process.wait(timeout=5)
                # A host ended this way writes no final report and nothing to
                # stderr (on Windows it exits 1), so say so in its own log.
                stderr.seek(0, os.SEEK_END)
                stderr.write((f'[host_session] {label}: still running after {time.monotonic() - started:.0f} s, '
                              f'ended by its owner ({exit_record["ended_by"]}, exit code {process.returncode}); '
                              'no final report was written\n').encode())
                stderr.flush()


@contextmanager
def owned_session(argv, output, name, *, environment=None, start_timeout=30, call_timeout=180, journal=True):
    """``owned_process`` plus a ``DevClient``: stdout/stderr as ``<name>.stdout``/``.stderr``."""
    from scripts.dev_client import DevClient
    output = Path(output)
    stdout_path, stderr_path = output/f'{name}.stdout', output/f'{name}.stderr'
    with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
        with owned_process(argv, stdout, stderr, stderr_path, label=name, evidence=output,
                           environment=environment, start_timeout=start_timeout) as (process, port):
            with DevClient(port, timeout=30, journal=output/f'{name}.tcp.jsonl' if journal else None) as client:
                client.timeout = call_timeout
                yield client
                client.call('quit')
            if process.wait(timeout=30) != 0:
                raise ValueError(f'{name} host refused or faulted')
