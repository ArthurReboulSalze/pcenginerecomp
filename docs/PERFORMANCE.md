# Measuring dispatch and module builds

Measure compilation and guest simulation separately. A shorter TCP replay can
reflect presentation pacing, startup, polling or different guest work; it does
not establish a faster native dispatcher. Correct guest results and independent
reference checks remain prerequisites for accepting an optimization.

## Inactive gameplay-adapter hooks

Adapter-free hosts compile pending-hook state and before/after adapter work out
of instruction boundaries. Compiled adapter hosts cache their immutable mode
once, rather than making an out-of-line query per instruction. Cold settings,
identity, checkpoint and diagnostic checks remain in place. This does not change
guest clocks, native/reference accounting or checkpoint formats.

The [reusable host benchmark](../examples/inactive-adapter/README.md) measures
actual desktop host callbacks through fixed-work TCP instruction windows, with
separate baseline/candidate SDKs and own-package states. Expected instruction
budget exhaustion is explicitly a benchmark endpoint, not successful route
progress. It compares complete serialized state without normalizing clocks or
counters, and records interleaved samples, process CPU, wall time and polling.
It is not a core-only microbenchmark, physical audio/GPU test or proof of the
cause of any historical retail-game timing difference.

One comparison used three interleaved ABBA groups per mode, with three fresh-host
segments per logical sample. Each segment performed 250,000 untimed warmup
instructions and exactly 6,000,000 timed native instructions, within the original
recipe limits. All 144 raw windows (48 aggregate samples) matched complete
HOST/adapter/CORE state, RAM, RGB, guest ticks and native work without
normalization. Total work was 864 million timed plus 36 million warmup native
instructions, with no fallback or guard misses.

These are median **summed process-CPU seconds for three separate windows**,
not continuous execution or end-to-end workflow durations:

| Authored mode | Baseline | Candidate | Candidate / baseline |
| --- | ---: | ---: | ---: |
| Adapter-free scalar | 1.2500 | 1.2500 | 1.0000 |
| Compiled-pristine scalar | 1.2500 | 1.2578 | 1.0063 |
| Compiled-pristine span-eight | 1.2656 | 1.2734 | 1.0062 |
| Enhanced span-eight | 1.3906 | 1.3906 | 1.0000 |

Compare baseline and candidate within each row. Enhanced mode changes guest
control flow, so these rows do not measure adapter overhead against vanilla.

Every CPU and wall-time range overlapped. The observed CPU accounting grid was
15.625 ms; aggregation does not create a finer clock. Other machine activity
remained uncontrolled. This run establishes **no clear throughput improvement
or regression**. Optimized-object inspection independently confirms removal of
inactive hook calls; it does not explain an unrelated game's historical timing
difference. Complete distributions, group ratios and raw boundaries remain in
the private receipt; the public harness reproduces the method with new inputs.

## Repeated project admission

Continuation admission and launch preparation establish an operation-local
`verified_input_epoch()` from `pcerecomp.verification_epoch`. Inside that scope,
`project.verify()` admits each descriptor once and reuses a detached copy of its
parsed result. Every reuse and successful scope exit rereads bound raw files,
checks recursive membership and retained graph closures, and recomputes the
complete SDK source identity. Same timestamps do not exempt changed bytes.
Nested exceptions poison the scope; no entries survive its outer exit.

This optimization skips repeated parsing and derivation only. Producer,
compiler, dependency, generated-operation, package, checkpoint and permit checks
are still required at their original boundaries. Standalone verification outside
an explicit epoch performs full admission. It cannot make a newer controller
compatible with a frozen older SDK or its checkpoints.

Overlay derivation also validates immutable RAM geometry once per operation,
uses strict byte/bank checks for individual writes, and rejects machine changes
before returning. Public standalone RAM-range queries still validate afresh.
There is no global geometry cache.

On authored inputs, the geometry change preserved exact output while reducing a
2,000-indexed-store derivation from 5.385s to 0.801s in one instrumented run.
A separate 4,096-identity history reduced six complete graph admissions to one
inside an epoch, with identical results: 0.857s to 0.459s including the final raw
seal. These are bounded Python admission measurements, not retail continuation,
native dispatch, compile-time or gameplay speed claims.

A fresh, instrumented authored continuation also exercised the integrated
operation scopes through real audited builds and TCP checkpoint forks. Across
its complete workflow, 32 `project.verify` calls required 20 full derivations;
12 reused admitted graphs while fresh raw validation continued. The workflow
includes preparation/build work outside the scoped operations and three
continuation launches. Its native/reference results matched and pending audio
was preserved. This is measured reuse, not a before/after retail timing claim.

## Operation-local lowering proofs

Continuation previously regenerated both complete modules before and after its
zero-work probes. A verified input epoch now retains each successful exact-SDK
lowering proof for that operation. The first request still emits the complete
translated C++ into temporary storage and compares all listed generated members.
Later identical requests reread the bound project, source graph and generated
members, check closed membership and recompute SDK identity before reusing the
small detached proof. Temporary generated output is discarded.

The proof key binds the descriptor, full admitted file graph, manifest, emission
options, observations, source arguments and current lowerer SDK path/revision/
source. Input changes, invalid requests and failed emission poison the epoch;
successful scope exit checks its raw closure again. Nothing survives the outer
scope, and standalone lowering still runs the complete regeneration gate.
Compiler, dependency, package, checkpoint, journal and permit verification are
not cached by this mechanism. It does not change guest state or make older SDK
packages portable.

`create_continuation` therefore needs one real emission per distinct package
instead of two, while each independent launch-preparation operation still
regenerates both modules. The [authored continuation workflow](../examples/checkpoint-continuation/README.md)
can record actual emission counts alongside its TCP/checkpoint comparisons.
The separate `scripts/benchmark_lowering.py` measures authored source/destination
graphs without a compiler or guest. Its fresh and reused phases share the same
parsed-project epoch, so their comparison isolates lowering reuse from the
earlier parsing optimization. AB/BA order, exact proof equality, raw-read counts
and complete input bindings are recorded; raw-read counts cover the instrumented
snapshot reader, not all filesystem activity. These measurements do not predict
retail migration, compilation or gameplay speed.

Fewer emissions do not guarantee a shorter operation. Retaining a reusable proof
requires additional raw closure checks; those checks can outweigh cheap lowering
on small graphs. Measure the intended consumer graph rather than extrapolating
from instruction counts or the number of avoided passes.

Initial measurements, before the fingerprint optimization below, used two Windows
AB/BA runs with declared NOP graphs. The larger case had 32,768
source and 65,536 destination identities over a 16 KiB authored image, varying
an unused MPR page to distinguish source contexts. Both modes retained
parsed-project reuse. Each phase requested
two proofs per package; fresh phases performed four complete emissions, while
reused phases performed two. Proofs and all original inputs matched.

| Declared source / destination identities | Fresh lowering, seconds | Reused proofs, seconds |
| --- | ---: | ---: |
| 8,192 / 16,384 | 3.514–3.529 | 3.762–3.996 |
| 32,768 / 65,536 | 11.360–11.556 | 9.365–9.427 |

The larger case was about 18% faster; the smaller case was about 10% slower
on average in these observations. Timings include the
instrumentation and final raw seal; other machine activity was uncontrolled.
These authored graphs contain no execution hits. They establish neither a
retail migration speedup nor compilation, native dispatch or hardware accuracy.

### Reducing small-graph fingerprint overhead

SDK identity checks now ask Git for the repository root and HEAD together, rather
than starting two processes. Canonical relative filenames are computed once, and
excluded filenames are filtered before file-type checks. Every call still walks
the original source namespace, obtains fresh file sizes and streams every selected
byte. Fingerprint encoding, Git-root/exported-SDK behavior and the validation
boundaries are unchanged; this is not a cached SDK identity.

A scoped profile identified 17 SDK checks and 34 Git processes. An interleaved
old/new/new/old comparison then repeated the existing fresh/reused AB/BA benchmark
on each version, using 8,192/16,384 authored identities. Both SDKs were real Git
roots: an exported SDK nested inside another repository would exercise a different
Git path and make this comparison misleading. Observer scripts, generated proofs,
source observations, options and non-descriptor input bytes matched. Descriptors
intentionally differed in SDK binding and path. Each reused phase retained the
same 393 snapshot reads and 85 content-revalidation calls across versions.

| SDK identity implementation | Mean fresh lowering, seconds | Mean reused proofs, seconds | Reused / fresh |
| --- | ---: | ---: | ---: |
| Previous | 3.684 | 4.001 | 1.086 |
| One Git query, canonical names once | 3.545 | 3.554 | 1.003 |

Reused phases ranged from 3.798–4.209 seconds before and 3.417–3.792 seconds
afterward: about 11.2% less elapsed time on average. Their mean overhead against
fresh lowering fell from 8.6% to about 0.3%. Fresh/reused timing ranges overlap,
so this does not establish universally zero overhead. These are four samples
per version/mode on one Windows host with uncontrolled concurrent activity;
they do not predict retail admission, compilation or gameplay performance.

## Authored dispatch workload

Configure with `PCE_BUILD_REFERENCE_PROBE=ON` and build
`pce-dispatch-benchmark`. The executable accepts one optional decimal iteration
count in `1..10000000` (default `100000`):

```text
build/pce-dispatch-benchmark.exe 100000
```

Use the executable name appropriate to the host. This authored workload uses
the capture reference plans, resetting CPU registers for each iteration and
executing the plan instruction followed by TMA through native dispatch. The
bus starts from each plan's authored RAM/ROM image and remains live across
iterations. An unsupported instruction, native miss or interpreted retirement
refuses the run.

Its output contains exactly `semantic` and `simulation_seconds`.
`semantic` records the workload name, plan and iteration counts, native and
interpreted retirements, master ticks, CPU cycles and an authored state/RAM
64-bit digest. That digest is a defined modulo-2^64 workload checksum, not a
cryptographic hash or a complete machine-state comparison. The measurement
script separately computes SHA-256 over canonical semantic JSON.

The probe's accumulated instrumented interval includes CPU setup, instruction
dispatch/execution, accounting and per-iteration checksum work. It excludes
process startup, per-plan image initialization, final RAM/generation checksum
work and JSON output. It is an authored CPU-dispatch microbenchmark, not a
retail game, device/rendering benchmark, hardware oracle or whole-program
performance result. A separate TCP replay verifies retained guest frames,
retirement totals, source identities and exposed CPU/device diagnostics.

## Reproducible receipt

`scripts/dispatch_benchmark.py` accepts `--spec`, a new `--out` path and optional
`--compare` successful baseline receipt. Paths in `inputs`, `implementation`
and `cwd` resolve relative to the specification file. Commands are nonempty
argv arrays, executed without a shell; shell operators and variable expansion
are not supported. Keep specifications, receipts and generated inputs private
under `.local/` when they contain local paths or derived code.

For a specification at `.local/performance/baseline.json`, this simulation-only
example runs an already built probe from the repository root. Replace the
checksum and compiler/host controls with the measured values before running:

```json
{
  "schema": 1,
  "workload": "authored-capture-dispatch-v1-100000",
  "cwd": "../..",
  "inputs": [
    {
      "path": "../../tests/generate_capture_reference_fixture.py",
      "sha256": "REPLACE_WITH_64_LOWERCASE_HEX_DIGITS"
    }
  ],
  "implementation": [
    {"path": "../../runtime/include/pce/runtime.hpp"},
    {"path": "../../runtime/src/runtime.cpp"},
    {"path": "../../pcerecomp/emitter.py"},
    {"path": "../../tests/dispatch_benchmark_probe.cpp"}
  ],
  "controls": {
    "compiler": "clang++",
    "compiler_version": "REPLACE_WITH_ACTUAL_VERSION",
    "flags": ["-O3", "-DNDEBUG"],
    "configuration": "Release",
    "architecture": "x86_64",
    "jobs": 2
  },
  "run": {
    "command": ["build/pce-dispatch-benchmark.exe", "100000"],
    "warmups": 1,
    "samples": 5
  },
  "timeout_seconds": 300
}
```

Include every immutable workload dependency in `inputs`: authored fixture
sources, generated plan/ROM/RAM data, workload configuration and the probe
source where applicable. Both compared specifications must use the same input
path labels and hashes. Record all changed compiler/runtime/generated source
and header files in `implementation`; they are fingerprinted for provenance
but may differ between baseline and candidate. Include the generated manifest
and all listed translation-unit/header identities in that provenance. The
example's short file lists illustrate the schema, not a complete provenance
inventory for every build.

```text
python scripts/dispatch_benchmark.py --spec .local/performance/baseline.json --out .local/performance/baseline-receipt.json
python scripts/dispatch_benchmark.py --spec .local/performance/candidate.json --out .local/performance/candidate-receipt.json --compare .local/performance/baseline-receipt.json
```

The script verifies pinned workload files before execution, then rechecks
inputs and implementation files afterward. It fingerprints the run executable
after any requested build and refuses a change during sampling. Each command
has a timeout of `1..3600` seconds and a 1 MiB output bound. Failed commands,
invalid/nonfinite timing, changed semantic results or changed pinned files
refuse the receipt. The output path must not already exist.

Run warmups are `0..10`; retained run samples are `1..50`. Defaults are one
warmup and five samples. Warmups are excluded from timings but must produce
the same complete semantic object as every measured sample. Receipts retain
all samples, median, minimum and maximum for instrumented simulation and
process wall time separately. Process wall time also includes startup, output
and the measurement wrapper's polling; report it under that name.

Comparison requires identical workload name, pinned input list, complete
controls object, recorded host fields, semantic object and semantic SHA-256.
No semantic fields are projected away. Controls are declared by the contributor,
not inferred from compiler invocations: verify the actual compiler version,
flags, target architecture, configuration, job count and commands. Additional
control fields such as `jobs` participate in exact comparison. The host record
contains system, release, machine and processor fields; it does not establish
identical load, frequency or thermal conditions. Keep those conditions stable
and describe exceptions. The reported ratio is baseline median divided by
candidate median; values greater than one mean a shorter candidate interval.

## Build measurements

An optional `build` object adds a separately timed command:

```json
{
  "command": ["cmake", "--build", "build", "--target", "pce-dispatch-benchmark", "--parallel", "2"],
  "scope": "total_build",
  "cache_state": "configured tree; all target objects removed; compiler cache disabled",
  "samples": 1
}
```

Add this object as `build` in the complete specification. Scope is either
`compile_only` or `total_build`; cache state is mandatory. The labels describe
your command's actual boundary: the script does not subtract linking,
configuration, generation or unrelated build work automatically. A target
build can include runtime compilation and linking. A module-object-only
command can measure compilation alone if its required generation/configuration
already exists and its exact inputs are recorded.

Build samples are `1..20`. Multiple samples require an explicit `prepare` argv
command before each timed build to establish the same cache state. Preparation
is outside the reported build interval. Use an owned preparation script with
fixed, verified scratch targets; avoid broad cleanup commands. Document whether
objects, generated sources, CMake state and compiler caches are warm or cold.
Use identical compiler, optimization/debug flags, architecture, job count,
target set and cache policy for both sides. Build comparison additionally
requires matching `scope` and `cache_state`. A one-sample build result remains
a single observation even though its summary includes a median.

Observed emission defaults to a 256-identity partition target, keeping
same-PC source variants together; the manifest reports any larger variant
group. `--partition-size` controls the target. `--single-unit` uses the current
exact-key dispatch and body sharing in one translation unit. It does not
restore the former linear variant chain. Compare those forms to isolate build
partitioning; a legacy-strategy comparison needs a separately pinned earlier
checkout and its generated source.

`pce_add_native_module` compiles each listed translation unit separately and
shares its object-library target across consumers of the same module/manifest
within one CMake configure tree. Headless and desktop links reuse those objects.
This is not a persistent cross-checkout compiler cache. All listed source and
header SHA-256 identities are verified; retain the whole generated artifact
set and manifest. See [CODE_CAPTURE.md](CODE_CAPTURE.md) and
[CONSUMER.md](CONSUMER.md) for contracts.

Report build timing, instrumented authored timing and retail TCP reproduction
as separate evidence scopes. Keep raw receipts and compare the guest workload
before describing any measured improvement.

## Local measurements — 23 October 2026

Windows x64, Clang 22.1.8, Release `-O3 -DNDEBUG -std=c++20`, two compiler
jobs maximum, no compiler cache. The old implementation is the retained
pre-optimization source/runtime from `833d602`; the candidate code revision is
`aa145d2`, source digest
`2b2cb6779ccf50927a3a698215d8802108c4beb86084019d02475a4802e45982`.
Both implement ABI 12. Exact inputs, implementation files, executable/object
hashes, commands and raw timings are retained in private receipts.

| Workload and measurement | Previous | Optimized | Scope |
|---|---:|---:|---|
| Compile full 44,832-identity / 57-context module into fresh objects | 353.221 s | 70.502 s | One sample each; **5.010×** baseline/candidate wall ratio; source generation, configuration, runtime compilation and linking excluded |
| Authored 78-plan dispatch interval, 15.6 million native retirements per sample | 0.201555 s median | 0.184116 s median | Five alternating measured pairs after one warmup pair; **1.09472×** throughput ratio / **8.65%** shorter interval |
| Ys III IPL/BIOS-entry bootstrap, 30 million retirements with continuous rendering | 3.059198 s median | 3.015789 s median | Five alternating pairs after one warmup pair; **1.01439×** whole-process wall ratio, including startup/media hashing/JSON/teardown |

The module comparison combines exact-key dispatch, shared translated bodies,
inline pure peeks and independently compiled partitions; it does not isolate
the contribution of partitioning alone. The earlier module has one 17,067,985-byte
translation unit. The candidate has 207 units plus a generated header totaling
22,988,937 bytes, with the largest unit 928,185 bytes. Source text grows while
compiler work falls. The 256-identity target retains the largest 3,695-variant
same-PC group in one unit. Both selections exclude the same temporary patch
span and compile the same 44,832 identities.

Each compile used a new owned output directory with generated input already
present. The two-job cap is identical; one monolithic unit naturally uses only
one compiler. Filesystem caches, frequency and thermal state are uncontrolled,
and a separate consumer test ran on the shared host. This is one local build
observation, not a cross-platform speed guarantee. Two consumers additionally
share every module object exactly once in compiled integration tests; that
structural result is separate from the compile-only timing.

The dispatch comparison uses the same exact authored fixture header, probe
source and compiler flags on both sides; the candidate links the final
partitioned authored module objects. Initial grouped samples are retained
separately; the table uses the later alternating pairs with compiler and toolkit
TCP runs stopped. Baseline intervals range 0.201201–0.201847 seconds; candidate
intervals range 0.184033–0.184448 seconds. Every sample has identical semantic
JSON: 15,600,000 native and zero interpreted retirements, 418,500,000 master
ticks, 62,700,000 CPU cycles and the same state/RAM checksum. The interval includes
CPU resets and checksum work; it is not isolated instruction latency or game
performance.

The bounded Ys III bootstrap uses identical original inputs, scripted buttons,
initial BRAM and final complete runner JSON on every sample. It retires 30 million
native instructions with zero fallback, completing 1,062 frames and reading
110 sectors. It runs without TCP. Its roughly 1.4% wall-time difference is much
smaller than the authored CPU result and is not an established campaign or
isolated guest-simulation speedup. The timing includes rendering and process
overhead. The separate consumer may still run on the shared host; repeated
results on other hosts are needed before generalizing.

The separate 93,735-frame SDL/TCP qualification matches all 25 retained guest
PNG hashes, the unchanged assistance journal and the complete previous
full-native guest report, including tier/guard counts. No TCP wall-time speedup
is claimed. Geargrafx independently qualifies the authored CPU path within
the limits in [REFERENCE.md](REFERENCE.md).

## Coverage viewer query work

The dark atlas viewer uses a bounded lightweight search cache, paginates match
indices and scans at most 1,024 contexts per asynchronous slice. A new query
cancels stale work; the default debounce is 120 ms. Empty queries do not build
search text. The cache retains at most 16,777,216 UTF-16 code units, approximately
32 MiB of character storage before engine overhead; it is not an overall
JavaScript heap limit.

A Node 24.15.0 comparison used an authored 85,000-context model, the prior
per-query `JSON.stringify` predicate and the exact new search-text function.
Five alternating trials per query produced identical ordered match indices:

| Query | Previous median | Warm-cache median |
| --- | ---: | ---: |
| Absent text | 53.13 ms | 1.59 ms |
| Evidence text | 56.17 ms | 3.17 ms |
| Original input digest | 58.14 ms | 2.71 ms |
| Digest with evidence filter | 46.73 ms | 4.93 ms |
| Evidence filter only, empty query | 2.24 ms | 2.94 ms |

The initial cache-building query took 98.03 ms and retained 13,957,000 code
units. These are local CPU-loop wall times, excluding DOM work, browser loading,
debounce and asynchronous scheduling. They are neither gameplay speedups nor
cross-machine browser latency guarantees. The filter-only case did not improve.
Separate headless software-browser checks exercise cancellation, pagination and
exact downloads on an 85,000-context atlas without enabling GPU rendering.
