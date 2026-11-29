# Synchronizing an external TAS

An imported movie supplies buttons. Reproducing its playthrough also requires
the same source bytes, startup state, controller topology, recording core and
timing. Successful import, native execution and a synchronized TAS are separate
results. Random checkpoint branches intentionally depart from the original
movie; qualify its baseline before using them to judge that movie's behavior.

[TASVideos' desync guide](https://tasvideos.org/DesyncHelp) is a useful initial
checklist: exact ROM revision/hash, recording emulator version, effective
settings, external cheats and the correct starting state. Confirm the original
movie plays correctly in its recording core before diagnosing a different
runtime. Inspect the emulator's movie-to-controller path as well as its CPU
and device implementation; a video is an outcome reference, not an input log.

## Recorder compatibility is part of the experiment

Keep the original movie, its core/version, sync settings, controller types,
source digests and input boundary. A released pad is not necessarily equivalent
to a disconnected port. A frame number alone does not identify the same CPU or
device boundary in different cores.

The importer retains this metadata but does not apply a foreign hardware model.
The current runtime has no qualified historical PCEHawk compatibility profile.
Do not call input-only BK2 support a promise to reproduce every BizHawk movie.
An explicit future compatibility profile must bind every effective setting to
the consumer's build/checkpoint identity, preserve the normal reference path,
and describe its limits. Environment variables outside that identity are
insufficient for repeatable checkpoint continuation.

For example, historical cores differ in speed-switch accounting, queued VRAM
accesses, IRQ timing and controller reads. Making a hardware-oriented default
imitate an old recorder without an explicit profile can regress ordinary ports.
The first objective is to measure the difference, not tune constants until a
picture happens to look right.

## Find the first meaningful divergence

1. Verify the raw ROM/movie hashes, effective controller settings and startup
   state. Check the actual buttons consumed by the core, rather than assuming
   an emulator's UI-facing controller API exposes movie playback.
2. Record sequential frame observations with named raw domains, exact sizes,
   hashes, clocks and an explicit sampling phase. Preserve CPU registers, all
   eight MPRs and device observations separately when available. Never fill an
   unobserved range with zero and label it a full-memory comparison.
3. Compare the full declared interval. Missing frames, missing required blocks,
   premature EOF and malformed data fail validation. Identical common prefixes
   are useful diagnostics, not a completed baseline.
4. Retain preceding frames around the first mismatch. Distinguish the first raw
   byte difference, temporary reconvergence and sustained divergence. In-flight
   stack/scratch differences can reflect different sampling points; a lasting
   change in game state needs investigation even if early registers matched.
5. Narrow the mismatch with a common instruction or device event. Bind logical
   PC, all MPRs, instruction bytes and clock units. Keep original timestamps and
   skipped intervals when inspecting aligned traces. A diagnostic offset or
   ignored range must never silently become whole-state parity.
6. Check the expected progression, deaths and final outcome over the complete
   original movie. Native/interpreter equality tests the translation path; an
   independent recording core is still needed to detect shared runtime defects.

Device comparisons also need the actual sampling point within an instruction.
The existing [software bus trace](BUS_TRACES.md) records callback chronology;
its timestamps are explicitly not an electrical bus-cycle certificate. Some
accesses have qualified local waits while general operand callbacks can precede
the remaining base-cycle accounting. Both native and interpreted paths can
share that behavior. A foreign-core comparison or boundary fixture must check
when a value became visible, not just that both paths read the same address.

Keep external observations private: raw RAM/VRAM, pictures, movies and guest
code can contain copyrighted assets. Public regression tests use authored
fixtures. Never import an emulator's foreign savestate into a toolkit checkpoint
or mutate guest state to make a synchronization test pass.

## Shared frame-evidence tools

`pcerecomp.replay_compare` provides an authored streaming writer and strict
comparator inspired by those reference tools:

```sh
python -m pcerecomp.replay_compare .local/reference/frames.jsonl .local/toolkit/frames.jsonl --history 8 --sustained-frames 20 --output .local/comparison.json
```

Exit status is `0` for equal declared raw domains, `1` for a valid comparison
with differences, or `2` for invalid/incomplete evidence. Existing report files
are never overwritten. The result includes the first differing frame/domain/
byte, preceding-frame digests and sustained-difference intervals. It still
validates later evidence after finding an early difference; corruption cannot
hide behind an already known mismatch.

Adapters call `validate_manifest(manifest)` and
`write_evidence(new_directory, manifest, frames)`. Each frame supplies
`{'frame': index, 'blocks': {domain_name: exact_bytes}}`. The manifest binds raw
source/movie/recording SHA256 values, each producer's core/settings identity,
the expected contiguous span and named domain sizes/descriptions/origins.
Both sides must declare the same phase contract and domain meanings; their
producer profiles and domain origins may differ and remain in the report.
The phase's `qualification_sha256` references the caller's retained mapping
evidence. It is a caller declaration, not an authenticated certificate or an
automatic proof that two emulators sampled the same instant.

The writer stores consecutive raw blocks in one payload with checked offsets,
rather than creating a file per frame. The canonical JSONL ends with a complete
span/body digest and whole raw-member size/hash closure. The reader checks
every block, terminal member, EOF and operation closure with bounded reads.
Missing/duplicate domains, truncation, growth, links and late member changes
refuse. It never shifts frames or ignores bytes to manufacture equality.

The current tool compares observations supplied by an adapter; it does not
launch an emulator, select a historical compatibility profile, prove gameplay
outcomes or replace native/reference checkpoint qualification. The authored
tests cover malformed streams and concurrent changes. A private real-core
instruction-boundary comparison correctly detects Ninja Spirit's known lasting
data mismatch; that validates this diagnostic, not a synchronized playthrough.

## Research references and limits

The current source recheck covers
[deepeel at 31528c68](https://github.com/r043v/deepeel/tree/31528c68dacd4fb5e4fd429a10156f56b2dc8e3b)
and
[m0boy at 44c5f890](https://github.com/r043v/m0boy/tree/44c5f89012b963b570e81d149caa7e3397979605).
Thanks to r043v (mk) for sharing these ideas and implementations.

Deepeel's PCE movie adapter selects a recorder profile, and its machine wrapper
changes timing settings as well as the frame cut. Its DSY tools compare named
state blocks and retain a short history around mismatches. Its instruction and
I/O traces help distinguish phase differences from changed execution. These
are useful mechanisms; the source also documents title-dependent calibration
limits. Its diagnostic common-prefix comparisons and optional ignores are not
adopted as qualification rules here.

M0boy's PCE host emits per-frame component fingerprints and CPU clocks. Its
external-reference adapters demonstrate binding recording settings and memory
domain geometry. Internal native/interpreter hashes do not independently prove
device accuracy, and a compact fingerprint does not cover every machine field.
Our comparisons must state exactly which raw domains and phase they checked.

## Ninja Spirit investigation

The imported USA movie's exact ROM binding and all input frames are verified.
Both the toolkit interpreter and its generated native code execute the input
stream, but the observed playthrough diverges from the original recording core.
The initial visible demonstration was therefore premature. A native instruction
count does not qualify it as a working TAS replay.

The independent original-core baseline and dense, read-only observations are
retained privately. Input order and a simple one-frame shift do not explain the
failure. Timing/controller controls improve some early differences without
closing the later gameplay divergence. This remains an open synchronization
investigation; there is no completed-TAS or game-completion claim.
