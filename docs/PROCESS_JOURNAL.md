# Process journal

Every host process the toolkit launches goes through
`pcerecomp.host_session.owned_process`: `qualify-route` and other
`owned_session` users, checkpoint-continuation probes, loader sweeps and replay
discovery. Each appends to a machine-local journal: a `start` line when a host starts, and an `exit` line
with its exit code and who ended it when its owner sees it stop.

```sh
python -m pcerecomp process-journal --around 11:30:19          # +/- 60 s, local time today
python -m pcerecomp process-journal --since 2026-11-29T09:00 --seconds 30
```

Each `exit` records the raw code, its hex form, a coarse outcome and the actor:

| outcome | meaning |
| --- | --- |
| `normal` | exit code 0 |
| `error` | nonzero code; `TerminateProcess`/`taskkill` usually report 1 |
| `crash` | Windows NTSTATUS failure such as `0xC0000005` (access violation) |
| `signal` | POSIX termination by signal |

`ended_by` is `self`, `owner-terminate` or `owner-kill`. A `start` with no
`exit` means the owner died or was killed before it could record one; the
report lists those separately.

Files are one JSONL per UTC day under `PCE_PROCESS_JOURNAL` (set it to `off`
to disable), defaulting to `%LOCALAPPDATA%\pcenginerecomp\process-journal` on
Windows and `$XDG_STATE_HOME` or `~/.local/state` plus
`pcenginerecomp/process-journal` elsewhere. Lines are single appends; a write
failure is reported once and never stops a run. The journal is diagnostics for
this machine, not qualification evidence, and is never published.

## Windows process auditing

The journal cannot see processes it did not launch, or who killed one of its
hosts from outside. With Windows "Process Creation" and "Process Termination"
auditing enabled (`auditpol`, administrator), the Security log records event
4688 for every start (with its creator) and 4689 for every exit (with its
status). Reading it requires an elevated shell:

```powershell
Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4688,4689; StartTime='2026-11-29 11:30:00'; EndTime='2026-11-29 11:31:00'} | Format-Table TimeCreated, Id, Message -Wrap
```
