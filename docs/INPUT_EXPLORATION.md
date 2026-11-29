# Bounded input-only exploration

For periodic checkpoint banks, recorded TAS inputs, random cohorts and
stagnation stopping, use the complementary [replay controller](CHECKPOINT_REPLAY.md).

`scripts/dev_explore.py` explores explicit input choices from an exact own-package
developer checkpoint. It persists a breadth-first frontier, raw captures and
attempt receipts so discovery can stop and continue without inventing work.
It does not force PC, registers, memory, RNG, branch outcomes or IRQ delivery.

This is a developer discovery controller, not a campaign player, save converter
or whole-game coverage certificate. The initial implementation launches headless
consumers only. It does not interrupt another project's process or take the
owner's screen/GPU.

## Start an explicit frontier

First build a consumer and create a genuine same-build checkpoint using the
[supported developer interface](DEV_SERVER.md). Keep its exact SDK, package,
media and source inputs in place. A checkpoint from another build is not a seed
conversion opportunity; use the separate [continuation contract](CHECKPOINT_CONTINUATIONS.md)
when its requirements actually apply.

Create a private choices file containing explicit port/mask/frame pulses:

```json
[
  {"port": 0, "mask": 0, "frames": 2},
  {"port": 0, "mask": 1, "frames": 2}
]
```

Each branch sends one ordinary input pulse, releases it, pauses and saves
`child.pcec` through the [schema-2 route controller](STATE_ROUTES.md). Button masks
use the existing [input contract](INPUT.md); this is not a new input encoding.

```sh
python scripts/dev_explore.py .local/exploration --descriptor .local/consumer/project.toml --build .local/consumer-build --seed .local/checkpoints/seed.pcec --choices .local/choices.json --max-cases 64 --max-depth 4 --max-frames 10000 --max-identities 65536 --case-seconds 30 --expand all
```

The frontier directory must be new. A fresh owned headless process starts from
the parent's exact checkpoint for each child. Official package launch admission
runs for every process; a stored exploration binding does not replace compiler,
binary or package audits. TCPRunner refuses desktop builds. It uses finite
timeouts, journals its wire operations and requires a natural developer quit;
faulted or force-terminated work does not become a completed case.

To continue pending work, omit seed and choices:

```sh
python scripts/dev_explore.py .local/exploration --descriptor .local/consumer/project.toml --build .local/consumer-build
```

Limits and choices belong to the original immutable configuration. Resume does
not reinterpret new CLI limit values as permission to enlarge that experiment.
Create a new frontier for a different package or policy.

## Policies, exact state identity and limits

`expand="all"` is the default. It schedules each explicit choice from each newly
retained checkpoint until the depth/case/frame bounds stop expansion. This is
bounded input branching, not exhaustive instruction-path or IRQ exploration.

Optional `expand="novelty"` forks descendants only when a completed child adds
new complete source keys. It is a heuristic: traversing already observed code
can be necessary to reach later new code. No-new-key paths may therefore hide
discoveries under this policy. It is not equivalent to the default search.

Coverage keys retain logical PC, all eight MPRs and encoded instruction bytes.
Only complete lossless raw captures contribute accepted keys. States deduplicate
only when the **entire checkpoint file SHA256** matches, including its encoded
clocks/counters/context. Visually identical screens or matching CPU/RAM subsets
are not equivalent states. There is no liveness-aware merge, ignored-clock
normalization or inferred IRQ equivalence.

| Setting | Default | Accepted bound |
| --- | --- | --- |
| Input choices | Explicit, required | 1..64 unique choices |
| Maximum cases | 64 | 1..100,000 retained frontier nodes |
| Maximum depth | 4 | 1..1000 |
| Total requested frames | 10,000 | 1..10,000,000 |
| Complete identity union | 65,536 | 1..1,048,576 |
| Per-case route seconds | 30 | Finite, greater than zero, at most 3600 |
| TCPRunner capture capacity | 65,536 | 1..65,536 per fresh case |
| JSON / individual retained artifact | 64 MiB / 512 MiB | Separate bounds apply |

The larger union bound does not enlarge a single legacy case capture. Capture
loss, unreadable observations and union overflow fail/cap explicitly; raw
artifacts remain available rather than silently dropping identities. Total
requested frames are charged before running an attempt, so interruption/retry
does not create unlimited work from a nominal frame bound. `accepted_frames`
counts completed accepted windows separately from requested effort.

## Persistent evidence and interrupted attempts

The frontier keeps `config.json`, `frontier.json` with its generation counter and
`cases/case-*/attempt-*/` directories. Each attempt retains its plan, journal,
launch information, raw capture, parent/child checkpoints and result receipt.
The controller locks its frontier while working. Do not share a frontier between
independent controllers or edit its artifacts to repair a failed receipt.

On resume it rechecks exact configuration, helper/SDK/package bindings, seed,
attempt plans and retained artifacts. Completed results are reconstructed from
their original raw capture/status/checkpoint evidence. Same-size edits with old
timestamps are still changes: hashes and original bytes, not mtime, establish
the retained closure.

If a prior claim remains `running`, the controller does not infer that its host
has exited. Retire that former **owned** guest first, then explicitly request:

```sh
python scripts/dev_explore.py .local/exploration --descriptor .local/consumer/project.toml --build .local/consumer-build --recover-interrupted
```

The flag is the caller's assertion that the old owner/process has been retired;
it is not an automatic process killer or proof that no host remains alive.
The interrupted attempt gets a failed interruption receipt and remains intact.
A retry uses a new attempt directory, preserving the earlier failure and plan.
Do not use this flag to compete with an active game or controller.

## Fresh accounting and trust boundary

Each accepted fork begins paused with zero fresh ticks/native/interpreted work
and the exact imported checkpoint origin. Its raw capture must preserve that
origin and match the final fresh tier counts. Saved checkpoint clocks/counters,
paused status and final natural-quit report must agree. Imported history and
pending audio remain imported; neither becomes new execution merely by loading
a checkpoint. Receipts explicitly retain `imported_work_is_fresh=false`.

These are internal, source-bound consistency checks. A Python runner callback is
a caller-trusted execution adapter and can fabricate mutually consistent data;
it is not an independent emulator/hardware oracle. Hashes do not authenticate a
remote peer, prove unvisited paths or certify a commercial campaign. TCPRunner
adds an actual supported owned-process path, but discovery evidence still needs
separate [native/reference qualification](NATIVE_DISCOVERY.md) and independent
references where relevant.

## Python API

```python
from scripts.dev_explore import initialize, explore, package_binding, TCPRunner

initialize(
    ".local/exploration", binding=package_binding(descriptor, build),
    seed_checkpoint=seed, choices=[{"port": 0, "mask": 0, "frames": 2}],
    max_cases=16, max_depth=2, max_frames=32,
    max_identities=65536, expand="all", case_seconds=30,
)
state = explore(".local/exploration", TCPRunner(descriptor, build), max_cases=1)
```

`explore(directory, runner, *, max_cases=None, recover_interrupted=False)` can
limit only the current invocation while preserving pending nodes. A runner is
`runner(parent_checkpoint, plan, new_case_dir)` and must return the complete
result contract validated by the controller. `TCPRunner(descriptor, build, *,
reference=False, capture_limit=65536, memory_ranges=())` optionally selects the existing bounded
interpreter-reference frame operation; the current CLI runs its default mode.
It does not invent a new reference RPC or make checkpoints portable.

`memory_ranges` optionally records read-only physical bus ranges after the
route checkpoint, bracketed by equal settled paused-state observations. It
accepts at most 64 nonoverlapping ranges and 8,192 bytes in total; normal bus
read restrictions still apply. The resulting `memory.json` is hash-bound with
the raw case artifacts. It supports literal fixture expectations without
adding a write or state-forcing interface.

Failed and capped attempts remain failures. Resume rechecks their retained raw
artifacts too, including an overflow result that never entered the accepted
frontier. Ordinary execution exceptions retain bounded diagnostic artifacts;
partial captures are neither parsed nor promoted as successful coverage.

Accepted original captures can later feed [history composition](OBSERVATION_HISTORY.md)
or [discovery feedback](LOADER_WORKFLOWS.md), retaining each origin and fresh
window. An [advisory atlas](COVERAGE_ATLAS.md) helps inspect residual regions;
its inferred labels are not a substitute for accepted raw execution captures.

## Research and adoption

The design draws on r043v's [deepeel](https://github.com/r043v/deepeel/tree/a9050514293c2e82f5f89faf8fc9d61745f1fdce)
and [m0boy](https://github.com/r043v/m0boy/tree/1725a80847851dfa08584a48af3240b1ae5f5067),
including [sweep interfaces](https://github.com/r043v/m0boy/blob/1725a80847851dfa08584a48af3240b1ae5f5067/recompiler/include/m0boy/sweep.h)
and [host exploration](https://github.com/r043v/m0boy/blob/1725a80847851dfa08584a48af3240b1ae5f5067/targets/common/host/m0_explore.h).
This is the toolkit's own implementation. Input-only branching, explicit
frontier limits and source evidence are useful; foreign forced-branch/IRQ
semantics, loose state merging, fast-mode dead-flag elimination and unsupported
CD behavior are not transplanted into the strict runtime contract. Existing
full-MPR stable/shared emission already provides context-first grouping.

See the [authored coverage/explorer example](../examples/coverage-explorer/README.md)
for the reproduction interface. Model fixtures and actual TCP work remain
separate. This document makes no new live-run, hardware or whole-game claim.

The [input-driven RAM example](../examples/input-branches/README.md) goes further:
neutral/I choices produce different guest histories and write two instruction
variants at the same RAM PC/MPR. Actual reference captures prepare a new native
consumer; each build creates its own cold seed. Six native branches through
depth two then require literal memory expectations, exact full source counts
and independent same-parent typed checkpoint comparisons. It demonstrates the
capture-to-native feedback loop without cross-build checkpoint rebinding.
