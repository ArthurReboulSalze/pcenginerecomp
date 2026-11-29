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


@contextmanager
def owned_session(argv, output, name, *, environment=None, start_timeout=30, call_timeout=180, journal=True):
    from scripts.dev_client import DevClient
    output = Path(output)
    stdout_path, stderr_path = output/f'{name}.stdout', output/f'{name}.stderr'
    with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
        process = subprocess.Popen([str(part) for part in argv], env=offscreen_environment(environment),
                                   stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            deadline = time.monotonic() + start_timeout
            while True:
                text = stderr_path.read_text(encoding='utf-8', errors='replace')
                match = re.search(r'PCE_DEV_PORT=(\d+)', text)
                if match:
                    break
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise ValueError(f'{name} host did not start: {text[-1000:]}')
                time.sleep(0.02)
            with DevClient(int(match[1]), timeout=30, journal=output/f'{name}.tcp.jsonl' if journal else None) as client:
                client.timeout = call_timeout
                yield client
                client.call('quit')
            if process.wait(timeout=30) != 0:
                raise ValueError(f'{name} host refused or faulted')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
