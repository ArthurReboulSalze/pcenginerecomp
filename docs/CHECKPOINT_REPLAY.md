# Checkpoint and TAS-input replay

`scripts/dev_replay.py` explores around an ordinary recorded input route. It
replays the baseline in one headless process, saves full own-package checkpoints
at an explicit frame interval, and starts fresh isolated trials from those cuts.
Each trial keeps its own process alive across input chunks. It needs no desktop
window, GPU capture, title-specific addresses or game-code patches.

This complements the [explicit input explorer](INPUT_EXPLORATION.md). A recording
is a route into states worth exploring, not proof of complete game coverage.
The approach draws on r043v's checkpoint/TAS exploration ideas in
[deepeel](https://github.com/r043v/deepeel) and
[m0boy](https://github.com/r043v/m0boy). The implementation uses the toolkit's
existing audited launches, checkpoints, ordinary inputs and lossless captures.

## Import a button recording

The canonical `pce-input-recording-1` document contains a raw source binding,
one through five input ports and run-length encoded frame/mask pulses. Button
masks use the existing [input contract](INPUT.md), including six-button masks.
Python callers can use `make_recording(source_path, runs)` and
`write_recording(recording, new_path)` from `pcerecomp.replay_inputs`.

The initial BK2 adapter accepts bounded, input-only PC Engine two-button logs:

```sh
python -m pcerecomp.replay_inputs import-bk2 .local/movie.bk2 --source .local/game.pce --output .local/recording.json
python -m pcerecomp.replay_inputs validate .local/recording.json --source .local/game.pce
```

Supply the actual BK2 ZIP, not a download wrapper containing another archive.
The importer verifies the movie's ROM digest against the exact raw source,
without trimming headers, patching bytes or trying alternate ROM variants. Some
BizHawk versions put MD5 in the field named `SHA1`; the adapter retains the
original field and records its explicit digest algorithm. CRC-only bindings
are insufficient. Output writes are exclusive; existing recordings are preserved.

The recording retains the complete original BK2, member hashes, header, LogKey
and sync settings. Column order follows LogKey rather than guessed glyph names.
Foreign savestates, branches, reset/power actions, unsupported controller layouts
and six-button TurboNyma mode controls refuse explicitly. Nonblank BK2
`LoopOffset` also refuses: zero is a real infinite-loop start in BizHawk,
and converting it to a finite route would lose playback semantics. Generic authored
recordings can still use six-button masks. No foreign emulator state or core
configuration is installed. Input conversion alone does not establish TAS sync:
core timing, initial state and effective controller settings still need a
separate comparison.

See [external TAS synchronization](TAS_SYNCHRONIZATION.md) before treating a
movie's imported timeline as a working playthrough. In particular, the current
Ninja Spirit stream executes but remains desynchronized from its original core.

### Export an explicitly timed input file

Consumers with a separately qualified constant frame period can export an input
asset for the existing desktop/headless host:

```sh
python -m pcerecomp.replay_inputs export-ticks .local/recording.json --source .local/game.pce --output .local/movie.pcei --frame-ticks 358995
```

The period above is an example, not a universal movie compatibility setting.
The exporter writes explicit `PCE_INPUT 2`, binds source/recording hashes in
comments, pads unused button slots with zero and releases the final held input.
It checks integer overflow and the extended 65,536-event / 4 MiB limits. Bind the
resulting asset in a fresh audited consumer; do not append unbound launch flags
to an existing package. Legacy `PCE_INPUT 1` keeps its 256-event / 16 KiB limits.
Neither export nor a constant tick period compensates for foreign-core timing
or variable raster periods.

## Run isolated sweeps

First create a genuine paused checkpoint in the exact audited headless consumer
package. Keep its SDK, inputs and build in place. Input frame zero must identify
the intended recording boundary; the controller records this caller declaration
and advances from the real checkpoint without adjusting clocks or counters.

Save that seed from a launch with the reference capability enabled. Every
replay host starts with `reference_enabled=True` (so `--reference` can switch
tiers), and a checkpoint's identity includes that capability; a seed saved
without it is refused at load with `checkpoint binary/module/source/media/profile
identity mismatch`. A failed case's receipt reason, also printed as `failure`
by the CLI, ends with the host's own last stderr line, because the controller
alone only sees the closed socket. Run this from the SDK checkout:

```python
from pathlib import Path
from pcerecomp import project
from pcerecomp.host_session import owned_session

out = Path('.local/seed'); (out/'checkpoints').mkdir(parents=True)
launch = project.prepare_launch(Path('.local/consumer/project.toml'), Path('.local/consumer-build'),
    dev_port=0, start_paused=True, checkpoint_dir=out/'checkpoints', reference_enabled=True)
with owned_session(launch['command'], out, 'seed') as client:
    client.call('save_checkpoint', name='seed.pcec'); client.call('quit')
```

The controller drives every input itself, so build the sweep package without an
`[input_script]`. Because a historical `recorder_profile` other than `hardware`
requires an input script, a sweep package uses the hardware profile. That is
sufficient for coverage, which does not depend on the movie staying
synchronized; the [movie stagnation](#movie-stagnation-is-a-report-not-a-cut)
report says when the replayed movie stopped reaching new code.

```sh
python scripts/dev_replay.py .local/replay --descriptor .local/consumer/project.toml --build .local/consumer-build --seed .local/checkpoints/seed.pcec --recording .local/recording.json --baseline-start-frame 0 --baseline-frames 3000 --seed-interval-frames 300 --trials-per-cohort 4 --chunk-frames 300 --min-frames 18000 --stagnation-frames 1800 --max-frames 36000 --min-wall-seconds 300 --max-wall-seconds 600
```

The initial checkpoint joins periodic cuts and the final baseline cut. The
default four trials in each of three cohorts means twelve trials per seed:

| Cohort | Inputs |
| --- | --- |
| `random` | Deterministic random masks held for bounded intervals |
| `recorded_segments` | Deterministically selected consecutive recording segments |
| `random_no_menu` | Random masks with Select and Run removed on every port |

This is recorded-segment sampling, not a game-aware TAS editor. Random choices
can die, pause, reset through a game's own menu or remain stuck. They never
force PC, RAM, registers, RNG, interrupts or branch outcomes. The SHA256-counter
generator binds each hold block to its seed, cohort and absolute input offset;
changing chunk boundaries does not change the generated timeline.

Guest frames and real seconds are separate settings. Stagnation means no newly
executed full code identity for the selected number of guest frames, after both
minimums are met. Stagnation decisions occur at complete chunk boundaries; a
newly observed identity resets the timer to that chunk's end, not an invented
instruction timestamp. Frame and wall caps take precedence and retain their
actual stop reason and minimum-met flags;
reaching a cap never implies exhaustive discovery. Five minutes of unthrottled
guest frames is not five minutes of real testing. Host startup/admission and
final audit time are separate from the active trial clock.
The API/CLI defaults to no real-time minimum; pass `--min-wall-seconds 300`, as
above, to require mk's five-minute active-trial minimum explicitly.

Configure the consumer's own instruction/tick/wall limits for the declared
experiment before building. The controller does not rewrite a launch command
to bypass package limits. Long input sequences and slow hosts can hit a deadline
before a complete chunk; interrupted work remains failed rather than accepted
as a completed trial.

### Movie stagnation is a report, not a cut

The baseline replays the whole imported movie. When a long stretch of it
executes no new code, the movie has probably stopped matching the game: a
desynchronized TAS usually leaves the player stuck on a menu, a death loop or
a wall. The baseline result carries a `movie_stagnation` record with every
stretch of at least `--movie-stagnation-frames` guest frames (default 36000,
ten minutes at 60 fps) without a newly executed identity, the longest such
stretch and `probably_desynced`. Stretch bounds are chunk boundaries, like the
trial stagnation timer above.

This follows deepeel's `--tas-stall` heuristic. It is evidence for a reader,
not a stopping rule: the movie still runs to its declared end, its coverage is
still counted, and branch seeds are still cut along it. Coverage does not need a
synchronized movie; a desynchronized one simply contributes less. A flagged
movie is a reason to check synchronization before using it to judge the game's
behavior ([Synchronizing an external TAS](TAS_SYNCHRONIZATION.md)). A movie
that sits in one area by design can also trip the threshold, so the flag never
proves desynchronization either.

Experiments initialized before this setting existed omit the record and
resume unchanged.

Add `--reference` for interpreter discovery; omit it to exercise the configured
native/hybrid path. Fallback and guard misses remain explicit. This switch does
not qualify generated code. Feed useful original captures through the supported
feedback pipeline, build a new audited package, and compare its own native,
reference and repeat runs separately.

## Novelty, receipts and resume

Novelty keys are logical PC, **all eight MPRs** and stored instruction bytes.
Only actually retired identities count. Imported checkpoint work, static roots,
foreign maps and inferred labels do not become fresh executed coverage.

The additive paused `capture_identities` endpoint supplies historical bytes
directly from the bounded collector. Reading today's RAM cannot reconstruct
an earlier self-modifying identity. Its schema-2 pages and retirement token
must agree with the current summary; complete final raw captures must contain
the same full keys after natural quit. The existing code-free schema-1 source
pages stay unchanged. Captures and recordings can contain private game bytes:
keep the entire experiment out of Git.

Durable claims precede hosts. Receipts bind the package, controller, input trace,
raw capture, checkpoint, wire journal and stopping decisions. Baseline cuts and
trial-end checkpoints are retained; per-chunk full checkpoints are unnecessary.
Resume reconstructs the union and progress from retained receipts and rechecks
raw hashes, including failed-attempt evidence. A mutable `state.json` is not
authority to invent completed work.

The supported replay document is `pce-checkpoint-replay-2` (schema 2). Original
`chunks.jsonl` records retain every input pulse and historical-byte witness;
results reference their exact pinned trace instead of embedding it again.
Receipts and state keep compact case summaries, with one global identity union.
Resume streams and revalidates original records, complete final captures and
all file hashes. Raw trace/capture artifacts remain bounded to 512 MiB and
1,048,576 identities; ordinary metadata is bounded to 64 MiB. Only the cumulative
state projection uses a separately bounded 512 MiB canonical streaming writer.
Some capture loading and artifact hashing still read whole bounded files; this
does not promise constant memory use throughout.

For repeated launch admission in one bounded API operation, the existing
[verified input epoch](PERFORMANCE.md#repeated-project-admission) can reuse parsed
graphs while rechecking raw source/package/compiler inputs at their required
boundaries and at successful scope exit:

```python
from pcerecomp.verification_epoch import verified_input_epoch
from scripts.dev_replay import run, ReplayTCPRunner

with verified_input_epoch():
    result = run(directory, ReplayTCPRunner(descriptor, build), max_trials=24)
```

The epoch is operation-local and retains no cache after exit. It does not
replace normal launch admission, make a changed SDK compatible, or transfer a
checkpoint between packages. Retain successful scope closure with the result.

Schema-1 experiments are retained as historical evidence and refuse conversion
or reinterpretation. Initialize a new directory with current helper bindings.
An unchanged consumer can still use its genuine own-package checkpoint through
ordinary launch admission; changing a controller does not authorize checkpoint
rebinding across packages.

To continue, repeat the command with the same directory, descriptor and build,
omitting `--seed` and `--recording`. Existing immutable limits remain in force.
`--max-trials` bounds work in one invocation. `--recover-interrupted` requires
the former owned process to be retired; it starts a new attempt from the seed
and preserves the old failure. It never turns a terminated host into a natural
quit. Checkpoint portability remains governed by the separate
[continuation contract](CHECKPOINT_CONTINUATIONS.md).

Explicit recovery can preserve a truncated current/pending projection byte for
byte, with original/retained hashes, then reconstruct from the checked immutable
claims. It also handles an interrupted initial projection. Changed claims or
foreign configuration still refuse. A crash between archive rename and sidecar
publication leaves an unreceipted archive requiring investigation; it never
becomes evidence of completed guest work.
