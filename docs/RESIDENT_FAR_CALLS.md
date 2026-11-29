# Resident sources and proven stack transfers

RAM/CD analysis supports two additional opt-ins: explicit resident bytes from
one closed RAM snapshot, and the `bounded-ram-cd-stack-values-v1` analysis
policy. They can be used together or independently. ABI 29, runtime execution
and the older analysis policies remain unchanged.

## Compose a resident source with CD overlays

Some games keep shared routines in RAM while loading other code into separate
banks. A CD group's fetch may cross into those shared routines only when their
bytes are explicitly supplied and authenticated:

```sh
python -m pcerecomp declare-cd-loads load-map.json --disc game.iso --toc game.toc --analysis-policy bounded-ram-cd-stack-values-v1 --resident-snapshot .local/resident-snapshot --resident-range 0x104000:64 --call-depth 8 --out .local/composed
python -m pcerecomp verify-cd-loads .local/composed/roots.json --disc game.iso --toc game.toc
```

The numbers are an authored example. Repeat `--resident-range` for separate
canonical physical start/length pairs. Every selected byte must exist in the
same closed System Card snapshot. Supported ranges are standard CD RAM
`$100000..$10FFFF` and canonical WRAM `$1F0000..$1F1FFF`.

The declaration copies a closed `resident/` bundle with the original snapshot,
selected ranges, segment hashes and numeric residency contract. Admission
rederives that bundle and the full analysis graph. Every fetched byte records
either its CD load/disc offset or its resident snapshot/region/offset. Current
logical PC and all eight MPRs still identify the instruction; the snapshot's
original mapping and package provenance remain in the copied evidence.

Each alternative CD group must be disjoint from every resident span. Even an
overlap containing identical bytes is refused. Excluded data stays nonexecutable;
missing resident bytes remain a fetch frontier. This does not splice several
historical snapshots into one assumed memory image or infer ordered overlays.

The snapshot must bind the same complete disc identity and any recorded TOC.
Prepared consumers additionally require the exact snapshot boot mode, profile,
firmware and asset contract, including BRAM selection. Capture from a consumer
with the intended explicit TOC before composition; adding a TOC later changes
that machine contract. Wrong firmware, profile or assets fail before preparation.
The complete copied resident graph counts toward the CD declaration's 64 MiB
bound and remains pinned through emission, consumer preparation and managed
module/history archives.

Residency is an explicit consumer assertion about a selected source range.
A snapshot proves reported bytes at its original paused epoch, not that those
bytes remain installed during a later CD load. Runtime source guards remain
mandatory. Composition creates static candidates, not an executed checkpoint,
retired instructions or evidence of a natural loader route.

Python callers use:

```python
cd_loads.declare(map_path, output, disc=disc, toc=toc,
    analysis_policy="bounded-ram-cd-stack-values-v1",
    resident_snapshot=snapshot_path,
    resident_ranges=[(0x104000, 64)], call_depth_limit=8)
```

`resident_sources.admit`, `copy_resident` and `load_resident` expose the same
closed source selection for tooling. The original snapshot namespace and copied
resident bundle are protected from nested declaration/preparation outputs.

## Analyze supported far transfers

Select `--analysis-policy bounded-ram-cd-stack-values-v1` on
`discover-overlay`, `discover-origin-overlay` or `declare-cd-loads`. Loader
sweep plans may select the same policy in their existing `analysis` object.
No resident source is required when the allowed snapshot/load bytes already
contain every target. Both the policy and exact options are rederived on load;
older readers refuse them rather than silently using different analysis.

The new policy tracks byte values and source origins produced by analyzed
JSR/BSR and register pushes. Supported pulls and register transfers preserve
those origins. RTS follows a destination only when both consumed bytes are
known, computing the actual 16-bit word plus one using the current MPR mapping.
An original balanced call word produces a matched `return` edge. A synthesized
or transformed word produces a `reconstructed_return` edge with both byte
values and their generating instruction identities. This is a proven transfer,
not proof of a conventional call or complete routine.

The analyzer executes these abstract operations individually. It does not
accept caller-trusted summaries that skip a thunk or invent its effects.
Replacing a byte with the same numeric value still records its new origin.
Unknown status bytes stay unknown. Known stack loads require a real analyzed
TXS establishing SP and a cell written on that path; ordinary snapshot RAM and
initial stack contents are never treated as constants. Absolute indexed reads
retain normal page-crossing behavior before physical alias lookup.

Code writes, direct or aliased stack stores, uncertain indirect writes,
block/device effects, incompatible stack mappings and SP replacement with live
stack state remain barriers. Depth, mapping/state limits and a fixed aggregate
symbolic-cell bound stop with explicit diagnostics. The older policy retains
its original conservative saved-word-pop barrier and exact graph shape.

This does **not** yet recover arbitrary far-call conventions. Thunks that read
inline targets through RAM pointers, update a RAM bank stack, or require broader
mutable-memory flow still stop at those unsupported effects. In particular,
source inspection of the retained Ys III thunk shows saved-return *reads*,
inline target lookup and bank-stack state; these operations need further work.
That observation does not establish a rewritten caller return or qualify that
whole thunk under the new policy.

## Declared bank-call thunks

A consumer can instead declare such a thunk's effect explicitly. With a
stack-value policy, `declare-cd-loads --thunks thunks.json` (or `thunks=` in
`cd_loads.declare`) accepts up to 64 data-only contracts:

```json
[{"entry": 16400, "body": [72, 165, 15, 83, 8, 104, 96], "target_offset": 5,
  "continuation": 3, "slot": 3, "banks": [129, 130]}]
```

`entry` is the thunk's logical PC and `body` its exact source bytes. The inline
target word sits at the call site plus `target_offset`, and the caller resumes
at the call site plus `continuation` (both 3..32). `slot` (2..7) is the MPR slot
the thunk maps for the callee and `banks` the sorted values the consumer admits
for it. The contracts are canonical analysis options, so they are bound into
the declaration and rederived on load.

A `JSR` to a declared entry first requires every body byte to be authenticated,
executable and identical under the caller's mapping. It then reads the inline
word from authenticated group or resident bytes, recording each byte's
provenance. The callee is analyzed under each declared bank from an empty
abstract stack, so nothing is trusted about how it returns. The caller resumes
at the continuation with its own mapping, call frames and stack proof, with
registers unknown. A mismatched body, an unauthenticated inline byte, or a
callee outside the group's sources stays an explicit frontier. The thunk body
itself is not traversed or emitted by this rule.

Without execution evidence the contract is a consumer assertion, like selecting
residency. Derived callee instructions remain declared candidates, and emitted
code keeps its full-MPR and exact-byte guards. Graphs and declarations without
thunks are unchanged.

## Returns and banks proven by execution evidence

`declare-cd-loads --evidence-history HISTORY` (or `evidence_history=`) admits an
[observation history](OBSERVATION_HISTORY.md) and stores its executed identities
(logical PC, all eight MPR bytes, exact instruction bytes; any native or
interpreted hit) in the analysis options, bound to the history's SHA256. Load
rederives the graph from those stored identities;
`verify-cd-loads --evidence-history HISTORY` additionally requires them to equal
what that history yields. Stack-value policies only. With evidence:

- **Proven returns.** A callee T returns normally under full mapping M if the
  evidence executed some `JSR T` at C under M *and* executed C+3 under M. Every
  analyzed `JSR T` under M then also continues at its own C+3 with the caller's
  stack proof and unknown registers (`evidenced_return` edges). A call without
  that pair of identities, or under another mapping, proves nothing; inline data
  after calls stays a frontier.
- **Thunk banks.** A declared bank is followed only if the callee's identity
  under that bank, with the exact bytes fetched from this group's sources,
  executed. Others become `thunk_bank_unevidenced` frontiers.
- **Thunk continuations.** The caller resumes past a declared thunk only if some
  executed call site of that entry also executed its continuation; otherwise
  `thunk_return_unevidenced`.

Nothing is inferred from zero-page bank bytes or snapshot RAM. Evidence proves
that code ran under a mapping; it does not prove every path through it.
Declarations without evidence are byte-identical to before.

## Declared jump tables

`declare-cd-loads --jump-tables tables.json` (stack-value policies) accepts up to
256 contracts `{"pc": 16386, "data": [124, 16, 64], "entries": 3}`: the logical
PC of a `JMP (abs,X)` dispatch, its exact three instruction bytes, and the
number of two-byte entries in its table at the instruction's base address. At a
matching dispatch every entry is read from authenticated group or resident bytes
with per-byte provenance and analyzed under the caller's mapping and stack proof
(`table_jump` edges, `summary.table_jumps`). Different dispatch bytes stop as
`jump_table_mismatch`; an unauthenticated table byte stops as
`jump_table_unproven`. With execution evidence, an entry is followed only if its
exact target identity executed (`table_target_unevidenced` otherwise), so an
over-declared entry count cannot introduce unexecuted code. Without a contract
an indirect jump remains an `indirect_jump` frontier.

## Qualification

The [authored example](../examples/resident-far-calls/README.md) copies shared
resident code through real guest firmware TII, loads alternative sectors with
actual CD READ commands, and compares whole-snapshot analysis with resident/CD
composition. It compiles both source types and checks native/reference routes
and same-build checkpoint suffixes using dummy/software drivers. It supplies
bounded internal evidence, with disclosed data gates and no proprietary inputs,
physical GPU, hardware timing or whole-title claim.
