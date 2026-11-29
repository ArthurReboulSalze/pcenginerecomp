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

Synchronization is not required for coverage discovery. A checkpoint replay
sweep counts whatever code the movie actually executes and reports long
stretches without new code as probable desynchronization instead of cutting
the movie ([movie stagnation](CHECKPOINT_REPLAY.md#movie-stagnation-is-a-report-not-a-cut)).
Synchronize when the claim is about the movie's own playthrough.

## Recorder compatibility is part of the experiment

Keep the original movie, its core/version, sync settings, controller types,
source digests and input boundary. A released pad is not necessarily equivalent
to a disconnected port. A frame number alone does not identify the same CPU or
device boundary in different cores.

The importer retains this metadata but does not apply a foreign hardware model.
An experimental `runtime.recorder_profile = "pcehawk-2.3.1"` profile (host flag
`--recorder-profile pcehawk-2.3.1`) applies a bounded historical recorder
configuration. It requires HuCard reset, a bound
input script, continuous video, explicit immediate VDC accesses, two-button
controllers and multitap on. The default `hardware` path retains its existing
timing. [Original WriteVDC/ReadVDC source](https://github.com/TASEmulators/BizHawk/blob/3b4d82defba557bc2c2988d3b03fa77b2b40e4ac/BizHawk.Emulation.Cores/Consoles/PC%20Engine/VDC.cs#L109-L111)
provides the one-cycle block-port expectation; matching that old core is separate from establishing
physical hardware accuracy. This is a limited compatibility profile, not an
implementation of every historical recorder quirk or a full-movie sync promise.
Do not call input-only BK2 support a promise to reproduce every BizHawk movie.
An explicit compatibility profile must bind every effective setting to
the consumer's build/checkpoint identity, preserve the normal reference path,
and describe its limits. Environment variables outside that identity are
insufficient for repeatable checkpoint continuation.

The selected profile is immutable configured state, included in the host's
checkpoint identity and consumer runtime recipe. Its explicit knobs are:

- One-cycle immediate VDC block-port waits; no sprite collision/overflow status.
- VBlank status/IRQ phases at 237/243 master ticks and a frame-latched display start.
- Historical IRQ1-before-timer priority and retirement-boundary polling using the
  pre-instruction I/mask values. Normal RCR and speed-switch timing stay in use.
- Live reads of standard P1. P2 through P5 are unplugged; nonzero initial,
  scripted, restored or remote masks for those ports refuse. Modern controller
  write/reset behavior remains in use.
- Historical block transfers retain A/X/Y without the hardware-mode stack
  saves, and an encoded zero length transfers zero bytes in 17 cycles. Both
  execution paths perform the translated transfer operations directly.
- VRAM-to-VRAM DMA follows `VDC.RunDmaForScanline`: writing LENR's high byte
  only requests it; at the end of the next scanline outside active display
  (before the line counter advances) all LENR+1 words copy at once with 15-bit
  VRAM addressing, LENR is left at `$FFFF`, and DV plus IRQ1 are raised when
  DCR bit 1 is set. Active display spans the frame-latched display start to
  `min(261, start + VDW + 1)`, the same bounds as the VBlank knob. Measured on
  The Legendary Axe II (#4068): the first lasting divergence from BizHawk moves
  from about frame 6,900 to after frame 10,000; Ninja Spirit is unchanged.

This is a tested subset, not a complete copy of the old emulator. Block reads
from PSG/timer/input/IRQ ports and block writes to the IRQ mask are unsupported.
Block writes that overwrite the current opcode, including backing-memory
aliases, also refuse: the old recorder's opcode refetch microsteps are unmodeled.
Interrupt vectors and first handler opcodes must be in immutable ROM; the
prologue must begin with PHA, PHX, PHY or NOP and use a RAM stack. These guards
bound the old recorder's different entry-clock/microstep behavior. Other cases
stop explicitly instead of silently using guessed compatibility semantics.

Recorder CORE schema 3 adds a profile tag, the mutable frame-latched display
start and the pending recorder DMA request after the ordinary guest/audio body.
Schema 2, which lacked the request, refuses with an instruction to regenerate
the checkpoint. Typed decode validates both
and the configured controller/VDC contract, rejects unfinished instructions,
and refuses cross-profile state. Ordinary hardware CORE schema 1 bytes and
module ABI 29 remain unchanged. Outer checkpoint-file schemas are independent
of this inner CORE version; no foreign emulator state is imported.

Native modules must declare the current `direct-recorder-block-v1` capability.
The preparer emits it, Python/CMake validate it, and hosts refuse recorder mode
for older modules until they are regenerated. Hardware mode still accepts older
compatible modules. Audited build/continuation checks retain complete generated
byte comparisons; a capability declaration alone is not execution evidence.

For example, historical cores differ in speed-switch accounting, queued VRAM
accesses, IRQ timing and controller reads. Making a hardware-oriented default
imitate an old recorder without an explicit profile can regress ordinary ports.
The first objective is to measure the difference, not tune constants until a
picture happens to look right.

## Choosing the recorder settings

`pcerecomp.tas_setup` reads an imported recording and names the runtime settings
for its recorder, or refuses one this toolkit does not model:

```sh
python -m pcerecomp.replay_inputs import-bk2 movie.bk2 --source .local/game.pce --output .local/recording.json
python -m pcerecomp.tas_setup profile .local/recording.json --rom .local/game.pce
python -m pcerecomp.tas_setup apply .local/recording.json --rom .local/game.pce --recipe .local/recipe.toml --output .local/recipe-tas.toml --script .local/movie.pcei
python -m pcerecomp.tas_setup locate .local/reference-frames.jsonl .local/toolkit-frames.jsonl
```

`profile` accepts only BizHawk 2.3.1 PCEHawk movies with a standard pad on port 1
and ports 2-5 unplugged. It refuses other cores (for example the Mednafen-based
TurboNyma/HyperNyma), other PCEHawk releases, extra or non-standard controllers,
unrecognized sync settings and non-BK2 recordings, each with the reason. A movie
without `SyncSettings.json` is assumed to use PCEHawk's defaults, and the report
says so. The report lists the runtime fields, the HuCard reset requirement, the
263 x 1365 = 358,995-tick frame period and the unsupported cases that stop
explicitly.

`apply` writes a new recipe beside an existing HuCard reset recipe, plus a new
input script exported at that frame period. It refuses a recipe whose cartridge
is not the movie's exact ROM, one that already binds an input script, or one whose
tick limit ends before the movie, and it never replaces an existing file. The
written recipe passes ordinary preparation validation. On the published Ninja
Spirit movie it reproduces the qualified input script byte for byte.

`locate` reads two complete `replay_compare` evidence streams and reports the first
differing frame and block and whether that difference persists. Exit status is
`0` when equal, `1` for a valid difference, `2` for invalid input and `3` for a
refused recording. None of these commands runs an emulator; a selected profile is
a precondition for synchronization, not proof of it.

### Known gaps found by measurement

Two further PCEHawk differences are documented but not modelled:

- `PHP` pushes PCEHawk's stored P, whose B bit is only set after `BRK`; the
  toolkit pushes B set, as on hardware. Games that save P into RAM keep a
  different byte (seen in The Legendary Axe II at `$1100`); B never affects
  execution.
- PCEHawk raises raster compare at the top of each line from its own counter
  (`$40` at display start, +1 per line, compared with `RCR & $3FF`). Modelling
  only that made The Legendary Axe II's raster interrupts land on BizHawk's
  exact lines but moved one Ninja Spirit stack byte away from BizHawk, so the
  rule is incomplete and stays out of the profile.

The Legendary Axe II still diverges after frame 10,000. Per-movie timing work
is not required for code discovery: TAS-driven exploration keeps coverage from
desynced replays and reports stagnation, as [checkpoint replay](CHECKPOINT_REPLAY.md)
describes.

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
Without a recorder profile, both the toolkit interpreter and its generated native
code execute the input stream but diverge from the original recording core, and an
early visible demonstration was premature. Input order and a simple one-frame
shift did not explain it; the cause was recorder-specific CPU, device and input
timing.

With `pcehawk-2.3.1` selected, the original 31,776 movie frames plus 600 neutral
frames now replay through the ending in a freshly prepared, audited consumer:

- Interpreter reference: 711,728,215 interpreted instructions, zero native,
  71,447 complete source identities, natural quit.
- Generated native code from that capture: 711,728,215 native instructions, zero
  interpreted, zero guard misses, the identical 71,447-identity source-hit ledger,
  and every host status field equal to the reference at seven boundaries (frames
  1,700 to 32,376) apart from the execution tier and its two step counters. Full
  WRAM and guest RGB are byte-identical at the movie end and the ending.
- From the frame-21,400 native checkpoint, 600 frames across the frame-21,697
  timing race: native and repeat checkpoints are byte-identical; native, repeat
  and interpreter source-hit ledgers agree (15,439 identities, 14,152,868
  instructions each); the typed native/interpreter HOST/CORE comparison is equal
  with only the four tier counters projected.
- Against the original BizHawk 2.3.1 core: the ending image matches exactly under
  the source-determined viewport projection (toolkit 352x242 cropped to rows
  4..237 equals the original 352x234). An earlier private profile run matched all
  31,882 observed game-update CPU register/full-MPR samples and frame cadence.

The strict raw comparisons against the original core still fail and are retained:
the movie-end frame differs by 59 pixels in a small region, and an earlier private
audit of the profile found nine of 31 sampled full WRAM snapshots containing 23
differing stack bytes in total. Claim
gameplay, cadence and ending synchronization, not all-RAM, all-pixel or core
parity. The movie, ROM, captures and generated code stay private.
