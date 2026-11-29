# Goal-directed beam discovery

Beam search tries bounded input alternatives from an immutable paused seed,
keeps the best `width` endpoints at each depth, then extends those endpoints.
Unlike a FIFO coverage sweep, selection uses explicit consumer goals and a
lexicographic score. Equal scores keep original parent/action order. Distinct
machine states remain distinct even if room, position or score agrees.

This is developer discovery. A selected input plan is not a native port,
a synchronized foreign TAS, machine equivalence, or whole-game coverage. Replay
that plan normally and qualify independent native/reference/repeat runs with the
checkpoint tools before making those claims. Source novelty is not goal progress.

The design draws on r043v (mk)'s [deepeel](https://github.com/r043v/deepeel) /
[m0boy](https://github.com/r043v/m0boy) checkpoint replay work and the bounded
branching/per-frame verification shown in
[Bears Gaming Den's Zelda search demonstration](https://www.youtube.com/watch?v=HfAOSa061d0).
This toolkit's controller, protocol and clone implementation are authored here;
those projects' emulator bridges, game assets and solvers are not bundled.

## Data-only consumer policy

`pcerecomp.beam_search.validate_policy` accepts `pce-beam-policy-1` JSON. There
is no Python expression evaluator or imported policy code. The shared toolkit
contains no title-specific addresses or automatic interpretation of health,
position, death, or room numbers.
Consumers provide their own source-bound meanings.

The top-level fields are:

- `bindings`: exact `checkpoint_identity` and `seed_core_sha256` lowercase SHA256 values. The backend must verify
  actual machine/source/profile bindings; copying policy values is insufficient.
- `observations`: 1..32 `{name,address,bytes}` declarations. Addresses are physical;
  widths are 1, 2 or 4 little-endian unsigned bytes. Only read-only RAM observations
  admitted by the backend are usable. A declaration cannot authorize I/O reads.
- `actions`: 1..64 uniquely named `{id,steps}` alternatives. Each step has positive
  `frames` and exactly five 12-bit input `masks`, including six-button pad inputs. RLE actions have at most 64 steps
  and 600 total frames. Every candidate starts from its parent's exact state.
- `score`: ordered `{name,direction}` terms, with `min` or `max`. Comparison is
  integer-only and lexicographic: the first differing term decides. Scores do not
  imply machine equality or execution coverage.
- `checks`: four explicit lists of `{name,op,value}` predicates. Operators are
  `eq`, `ne`, `lt`, `le`, `gt`, `ge`; values are unsigned 32-bit integers. At most
  64 predicates are accepted across all four lists.
- `limits`: positive finite `width`, `depth`, `branches`, `frames`, `wall_ms`,
  `batch`, `instructions`, `ticks`, `branch_wall_ms` bounds. Instruction/tick and
  branch wall limits apply separately to each candidate. The other bounds apply
  to the full search. The frame budget conservatively reserves full action sizes,
  including actions stopped early. `scheduled_frames` and executed frames differ.

Checks run at the initial state and every settled completed video-frame boundary:
all `invariants` must stay true; any matching `reject` excludes a candidate; any
matching `terminal` ends it without accepting a goal; all `goals` must match to
accept a goal. Empty goals never mean success. Priority is invariant, reject,
terminal, goal. The backend must stop immediately at the matching sample; an
endpoint that recovered after a transient violation cannot pass. A sub-frame
transient is outside this frame-sampled contract. No frame may be silently skipped.

An authored policy fragment, with deliberately meaningless synthetic RAM:

```json
{
  "observations": [
    {"name":"progress","address":1048576,"bytes":2},
    {"name":"health","address":1048578,"bytes":1}
  ],
  "actions": [
    {"id":"neutral","steps":[{"frames":2,"masks":[0,0,0,0,0]}]},
    {"id":"action","steps":[{"frames":2,"masks":[1,0,0,0,0]}]}
  ],
  "score": [{"name":"progress","direction":"max"}],
  "checks": {
    "invariants":[{"name":"health","op":"gt","value":0}],
    "reject":[],"terminal":[],
    "goals":[{"name":"progress","op":"ge","value":20}]
  }
}
```

This is a fragment, not a runnable game policy: actual bindings, limits, and
verified consumer addresses are required.

## Backend and accounting contract

`search(backend, seed_handle, policy)` uses a borrowed immutable seed.
`backend.evaluate(base_handle, plans)` returns one ordered result per plan;
`backend.release(handles)` retires generated immutable endpoints. Each plan carries
its action, named observations, checks, and finite execution limits. Backends must
never mutate the live owner or borrowed seed. There is no semantic-state deduplication.

Each result contains:

```text
handle: unique owned endpoint or null
outcome: completed | goal | invariant | terminal | fault | cap
observations: named integer endpoint values
samples: [{frame:0,observations:{...}}, ..., {frame:N,observations:{...}}]
work: {native,interpreted,frames,ticks}  # fresh deltas only
detail: diagnostic text
```

A reject is reported by the backend as `invariant`; the controller retains the
more specific `classification=reject`. Successful completed actions need exactly
the requested frames; stopped candidates need every sample through their final
completed frame. The endpoint observations must match the last sample. Results
that contradict the declared predicates or omit samples fail closed.

The report retains candidate parent indexes, action lineage, samples, scores,
outcomes, limits and fresh native/interpreted/tick/frame deltas. `executed_work`
sums **all** candidates, including discarded and failing candidates;
`selected_work` sums only the selected path. Imported seed work is excluded from
both. A backend exception or malformed batch sets `accounting_complete=false`
and `unaccounted_work_possible=true`; the raw returned batch remains diagnostic
proof rather than a successful search. Cleanup failures are failures.

`goal` means a sampled policy goal was found; `cap` reports a finite bound;
`exhausted` means no admissible endpoints remain. `limits_reached` is retained
even when a goal was found in a partially evaluated depth. A cap or fault is never
silently converted into goal success. All generated endpoint handles are released
before returning; `forward_plan` preserves the ordinary input-only selected route.

Batch size bounds transport work. The sum of each batch's sequential candidate
wall deadlines fits the remaining controller wall allowance; unavoidable host/RPC
overhead is measured and reported as a reached wall bound when necessary.

The pure authored fake-backend tests cover recursive pruning, stable ties,
lexicographic ranking, distinct equal-score states, constraint priority, transient
violations, missing frame samples, caps, source mismatch, and resource cleanup.
They are controller evidence, not retail-game, hardware, or external-TAS proof.

## Paused TCP host

Start a separate source-bound headless package with `--dev-branches on`, its own
checkpoint directory, and network pause. Active capture, WAV output and title
adapters are excluded from the clone contract. Do not attach to another
controller's guest. The CLI does not launch, quit, play, or change a host.

A session may bind an input script and the `pcehawk-2.3.1` recorder profile:
play a TAS to a frame, pause, and branch from there. The script drives only the
live host loop; candidates run on CORE clones with their own inputs, and the
live CORE/HOST are byte-checked before and after, so the paused route continues
exactly as it would have without branching. Clones are decoded with the live
bus configuration, so they run under the same recorder profile. In that profile
every candidate run must keep P1 within the standard two-button pad (mask 0..255)
and P2..P5 unplugged (zero); a batch that breaks this is refused before any
candidate runs.

```text
python scripts/dev_beam.py --port 55001 --policy consumer-policy.json --output new-search.json
```

`--reference` selects the interpreter path inside isolated candidates. Both modes
still need their own complete replay/checkpoint comparison before claiming native
parity. The policy's seed CORE digest and package checkpoint identity must match
the actual paused host. The output is exclusively created before execution and
contains canonical JSON; an existing report is never overwritten. No live-owner
checkpoint is rebound or imported. Every speculative handle, including the CLI's
seed handle, is released before disconnect.
The default TCP backend requests hybrid execution and therefore requires a
hybrid-configured host; `--reference` additionally requires `--dev-reference on`.

The abstract controller supports reject/terminal lists. A concrete backend may
explicitly reject unsupported predicates before execution; it must never silently
ignore them. The initial TCP implementation's precise accepted envelope is defined
by the branch transport documentation and its typed validation.

For a reviewed consumer, `project.prepare_launch(..., dev_port=0,
start_paused=True, checkpoint_dir=private_directory, reference_enabled=True,
dev_branches=True)` returns the opt-in argv. Use a headless build; desktop,
title adapters, capture/bus observers, WAV and BRAM export are refused; a bound
input script and the recorder profile are allowed.

## Ranking by new code

A policy with `"novelty": true` may use two extra score terms besides its RAM
observations: `novel_identities` and `distinct_identities`. The TCP backend then
sends `PBR2` requests (a flags byte after the magic; `PBR1` is unchanged), and the
host records, per candidate, every executed source identity (logical PC, all
eight MPR bytes, exact instruction bytes). Each result carries `novelty`:
`distinct` identities that candidate retired, how many were `novel` (never seen
by this branch session), `unreadable` fetches, and whether the counts are
`complete` (at most 65,536 identities per candidate).

Each candidate is measured only against identities from **earlier committed
batches**, not against its siblings, so a batch ranks fairly. Only a fully
committed batch extends the session's seen set (bounded at 4,194,304); a refused
or failed batch leaves it unchanged, like endpoint handles. A policy scoring
`[{"name": "novel_identities", "direction": "max"}]` therefore pushes the beam
toward code the session has not executed yet. Novelty is diagnostic: it counts
identities, it is not a capture to compile from, and a candidate's new code still
needs ordinary capture and native qualification.

The launch-plan CLI also accepts `--dev-branches` alongside `--dev-port`,
`--start-paused` and `--checkpoint-dir`. Start its reviewed argv in a separate
owned process, then attach the beam CLI. Use `--reference` for uncovered-code
discovery: the initial adapter treats native guard misses as failed diagnostics,
preserving their raw batch evidence rather than claiming strict native success.

Obtain the policy bindings from the paused host's `branch_seed` reply:
`checkpoint_identity` is the package/recipe binding and `core_sha256` becomes
`seed_core_sha256`. Drop this temporary handle with `branch_drop` after recording
the values. Never substitute a digest from an unrelated checkpoint or package.
The CLI creates and verifies its own seed against those values.

`branch_batch` accepts a `PBR1` little-endian packet carried as hex in a flat
8192-byte JSON request. The decoded payload is at most 3000 bytes; oversized RLE
plans must use smaller batches. Replies are bounded to 4 MiB. Each immutable
endpoint has a session-specific handle; the process retains at most 64 handles
and 64 MiB of CORE bytes. Explicit drops release them. Disconnect alone retains
the bounded pool for reconnect; process exit releases it. A malformed/failed
response can leave unknown handles: retire the owned test host rather than
guessing handles or attaching another controller.

Clone PCM is drained at entry and each 20,000 guest ticks at a settled
instruction boundary. Its drained sample hash/count and final pending PCM remain
diagnostic evidence; live PCM and HOST state are preserved byte-for-byte.
This clone drain schedule is explicit and does not imply normal-host audio
presentation equivalence. An indivisible instruction can cross a tick limit or
multiple video frames; those results are capped or failed, with missing frame
samples reported, never fabricated.

Transport-aligned safety ceilings are width 16, batch 16, 100 million instructions,
2 billion ticks and 60 seconds per candidate. A batch's combined wall allowance
is also at most 60 seconds. The engine prunes/retires discarded handles after each
batch and retires each consumed parent, rather than retaining an entire depth's
losers. The concrete host's additional handle/memory/response limits still apply;
resource rejection is explicit and cannot count as goal completion.
Start with width 2 and batch 3 for rich retail states; maximum numeric policy
settings need not fit the byte-limited pool. Synchronous batches service the next
TCP command after returning, so cancellation latency is bounded by the batch's
deadline rather than by an individual socket poll.
