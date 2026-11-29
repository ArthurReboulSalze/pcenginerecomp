"""A machine-local journal of host processes the toolkit launches.

When a guest process dies, its own output may be empty and the OS may log
nothing a normal user can read. Every launch through the toolkit therefore
appends a ``start`` line and, when the owner observes the end, an ``exit``
line with the exit code and who ended it. A ``start`` with no ``exit`` means
the owner itself died or was killed before it could record one.

Lines are JSON objects appended to one file per UTC day under
``PCE_PROCESS_JOURNAL`` (a directory, or ``off`` to disable), defaulting to
``%LOCALAPPDATA%\\pcenginerecomp\\process-journal`` on Windows and
``$XDG_STATE_HOME`` (or ``~/.local/state``) ``/pcenginerecomp/process-journal``
elsewhere. Each line is written with one append; a failure to write is reported
once on stderr and never stops the caller. The journal is diagnostics, not
qualification evidence, and stays on this machine.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time

SCHEMA = 1
_warned = False


def journal_directory(environment=None):
    """The journal directory, or None when disabled."""
    environment = os.environ if environment is None else environment
    configured = environment.get('PCE_PROCESS_JOURNAL')
    if configured is not None:
        return None if configured.strip().lower() == 'off' else Path(configured)
    if os.name == 'nt':
        base = environment.get('LOCALAPPDATA')
        return Path(base)/'pcenginerecomp'/'process-journal' if base else None
    state = environment.get('XDG_STATE_HOME') or (str(Path.home()/'.local'/'state'))
    return Path(state)/'pcenginerecomp'/'process-journal'


def classify_exit(code):
    """A coarse reading of an exit code; the raw code is always recorded too."""
    if code is None:
        return 'unknown'
    if code == 0:
        return 'normal'
    if code < 0:
        return 'signal'  # POSIX: terminated by signal -code
    if os.name == 'nt' and code >= 0xC0000000:
        return 'crash'  # NTSTATUS failure, e.g. 0xC0000005 access violation
    return 'error'  # includes TerminateProcess/taskkill, which usually report 1


def _now():
    return datetime.now(timezone.utc)


def _append(record, directory=None):
    global _warned
    directory = journal_directory() if directory is None else directory
    if directory is None:
        return None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory/f'{record["utc"][:10]}.jsonl'
        line = (json.dumps(record, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0), 0o600)
        try:
            os.write(descriptor, line)
        finally:
            os.close(descriptor)
        return path
    except OSError as error:
        if not _warned:
            _warned = True
            print(f'pcerecomp: process journal unavailable ({error}); continuing without it', file=sys.stderr)
        return None


def record_start(process, *, label, executable, evidence=None, directory=None):
    started = _now()
    record = dict(schema=SCHEMA, event='start', utc=started.isoformat(timespec='milliseconds'), pid=process.pid,
                  image=Path(str(executable)).name, executable=str(executable), label=label,
                  evidence=None if evidence is None else str(evidence), owner_pid=os.getpid(), cwd=os.getcwd())
    _append(record, directory)
    return dict(pid=process.pid, image=record['image'], label=label, started=started, monotonic=time.monotonic())


def record_exit(token, code, *, ended_by, directory=None):
    record = dict(schema=SCHEMA, event='exit', utc=_now().isoformat(timespec='milliseconds'), pid=token['pid'],
                  image=token['image'], label=token['label'], exit_code=code,
                  exit_code_hex=None if code is None else f'0x{code & 0xFFFFFFFF:08X}',
                  outcome=classify_exit(code), ended_by=ended_by, owner_pid=os.getpid(),
                  seconds=round(time.monotonic()-token['monotonic'], 3))
    _append(record, directory)


@contextmanager
def tracked(process, *, label, executable, evidence=None, directory=None):
    """Record a started Popen and, on leaving, how it ended.

    The caller decides how to stop the process; this only records what it saw.
    Set ``ended_by`` on the yielded dict to ``'owner-terminate'`` or
    ``'owner-kill'`` before stopping it, so the exit is attributed.
    """
    token = record_start(process, label=label, executable=executable, evidence=evidence, directory=directory)
    state = dict(ended_by='self')
    try:
        yield state
    finally:
        record_exit(token, process.poll(), ended_by=state['ended_by'], directory=directory)


def read_events(directory=None, *, since=None, until=None):
    directory = journal_directory() if directory is None else directory
    if directory is None or not directory.is_dir():
        return []
    events = []
    for path in sorted(directory.glob('*.jsonl')):
        day = path.stem
        if since is not None and day < since.date().isoformat():
            continue
        if until is not None and day > until.date().isoformat():
            continue
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                event = json.loads(line)
                moment = datetime.fromisoformat(event['utc'])
            except (ValueError, KeyError, TypeError):
                continue
            if (since is None or moment >= since) and (until is None or moment <= until):
                events.append(event)
    return sorted(events, key=lambda e: e['utc'])


def unfinished(events):
    """Starts with no recorded exit: the owner itself ended first."""
    exited = {(e['pid'], e.get('owner_pid')) for e in events if e['event'] == 'exit'}
    return [e for e in events if e['event'] == 'start' and (e['pid'], e.get('owner_pid')) not in exited]


def _moment(text):
    """ISO time, or local HH:MM[:SS] today, as UTC."""
    if len(text) <= 8 and ':' in text:
        parts = [int(p) for p in text.split(':')]
        local = datetime.now().astimezone().replace(hour=parts[0], minute=parts[1],
                                                     second=parts[2] if len(parts) > 2 else 0, microsecond=0)
        return local.astimezone(timezone.utc)
    moment = datetime.fromisoformat(text)
    return (moment if moment.tzinfo else moment.astimezone()).astimezone(timezone.utc)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcerecomp process-journal', description=__doc__.split('\n\n')[0])
    window = parser.add_mutually_exclusive_group()
    window.add_argument('--around', help='local HH:MM[:SS] today or an ISO time; shows events within --seconds of it')
    window.add_argument('--since', help='local HH:MM[:SS] today or an ISO time')
    parser.add_argument('--seconds', type=int, default=60)
    parser.add_argument('--directory', type=Path)
    args = parser.parse_args(argv)
    since = until = None
    if args.around:
        centre = _moment(args.around); since, until = centre-timedelta(seconds=args.seconds), centre+timedelta(seconds=args.seconds)
    elif args.since:
        since = _moment(args.since)
    directory = args.directory if args.directory is not None else journal_directory()
    events = read_events(directory, since=since, until=until)
    for event in events:
        local = datetime.fromisoformat(event['utc']).astimezone().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
        if event['event'] == 'start':
            print(f'{local}  start  pid {event["pid"]:>6}  {event["image"]}  [{event["label"]}]  owner {event.get("owner_pid")}')
        else:
            print(f'{local}  exit   pid {event["pid"]:>6}  {event["image"]}  [{event["label"]}]  '
                  f'{event["outcome"]} {event["exit_code_hex"]} by {event["ended_by"]} after {event["seconds"]}s')
    for event in unfinished(events):
        print(f'no exit recorded: pid {event["pid"]} {event["image"]} [{event["label"]}] started {event["utc"]} '
              f'by owner {event.get("owner_pid")} (the owner ended first)')
    if not events:
        print(f'no journal events{"" if directory else " (journal disabled)"} in that window')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
