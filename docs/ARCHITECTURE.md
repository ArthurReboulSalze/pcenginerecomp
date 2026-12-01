# Baseline architecture

This document describes both the implemented foundation and the contracts
for later subsystems. **Only components marked implemented exist today.**
The implemented runtime models part of the PC Engine/CD hardware and offers
headless and optional desktop hosts. Complete console compatibility remains
unqualified.

## Checkpoint-seeded replay discovery

The optional [beam controller](BEAM_SEARCH.md) ranks bounded input-only branches
from process-local immutable CORE handles. A paused headless host authenticates
its inputs, decodes a separate machine per candidate, and samples consumer RAM
predicates at the initial state and each settled completed video frame. It
checks the live complete CORE/typed HOST before and after evaluation. Only a
fully constructed bounded reply commits new handles; no clone is adopted into
the live host. A selected route requires separate ordinary replay qualification.
Inputs/media and immutable provider configuration remain bound to the original
package. Frame skips and indivisible deadline overruns retain failed diagnostics.

The [replay controller](CHECKPOINT_REPLAY.md) builds a same-package checkpoint
bank along a source-bound input recording, then keeps one fresh headless host
per random/recorded-segment trial. An additive paused schema-2 identity page
returns historical encoded bytes from the existing bounded capture collector;
the schema-1 code-free API is unchanged. Global novelty uses PC/full MPR/bytes,
and accepted results re-admit their lossless final raw captures, input traces,
exact checkpoints and original artifacts on resume. Guest-frame stagnation,
minimum active wall time and hard limits remain distinct. No serialized state,
CPU semantics, native lowering or ABI 29 encoding changed; new runtime source
identities still require fresh packages and own states.

## Coverage interchange and input discovery

The optional [historical recorder profile](TAS_SYNCHRONIZATION.md) keeps its
device/input configuration immutable and source-bound. Its frame-latched VBlank
display start is mutable guest state: only that profile uses inner CORE schema 2
with an explicit profile tag/latch extension. Default hardware remains schema 1
byte-for-byte, with module ABI 29 unchanged. Instruction-local IRQ sampling
temporaries must be consumed before a checkpoint; typed decode rejects invalid
profile/controller configuration and cross-profile CORE versions. Unsupported
recorder I/O and interrupt prologues stop explicitly. Native and interpreted
operations use the same qualified boundary and device helpers.

An advisory [coverage atlas](COVERAGE_ATLAS.md) binds an exact raw source hash
and size to reported classifications, lineage and complete PC/MPR/byte identities.
JSON and PNG carry the same canonical document; optional legacy channels report
their losses. Raw file coordinates are independent of CPU mapping, and neither
foreign classifications nor colors authorize emission. A self-contained dark
HTML viewer consumes this contract without networking, image decoding or GPU
rendering. Residual/padding/pointer analysis retains explicit hypotheses.

Atlas composition preserves complete original layers, source bindings and
contributor references. It unions classifications while retaining per-layer
range counts and original history selection policies. Duplicate original-input
identity contributions count once; conflicting mappings/counts refuse, and
partial projections remain unmapped. A separate hit-free static adapter uses
the official HuCard/boot declaration and discovery loaders to derive raw file
witnesses, including explicit SF2 selectors, headers and bit-reversed encoding.
Static witnesses remain distinct from observed retirement identities.

The [input explorer](INPUT_EXPLORATION.md) operates above the existing launcher,
TCP client and schema-2 routes. Each child restores its parent's own-package
checkpoint in a fresh headless process and performs ordinary input/frame steps.
Immutable claims precede case output; resume reconstructs mutable frontier
state from source-bound config and retained receipts. Exact checkpoint hashes
deduplicate states. Partial attempts remain failed, and explicit recovery
requires retirement of their former host. Inferred branch/IRQ states and
unproven liveness equivalence are outside this controller's execution contract.
Resume also verifies raw evidence retained by failed/capped attempts. Optional
bounded read-only memory snapshots require unchanged settled pause observations
and join the same hashed artifact closure; they add no guest mutation interface.

Track-mode CD audio decoding recognizes exactly TOC track count + 1 as the
leadout coordinate. [D9 end handling](CD_AUDIO_LEADOUT.md) uses the existing
inclusive stop clamp; D8 retains its separate out-of-range CHECK CONDITION.
No retained state fields or ABI encoding changed. Original package identity
requirements still apply to checkpoints after this runtime correction.

## Shared RAM/CD candidate analysis

The implemented [shared RAM/CD analyzer](RAM_CD_ANALYSIS.md) separates mutable
source authentication from traversal. Snapshot and CD-load adapters supply
checked byte/provenance callbacks and effective code/data permissions; one
bounded engine tracks direct flow, register/T facts and symbolic return frames.
Only balanced intact frames yield continuation edges, using the current MPR.
Potential code or saved-return mutations stop. Versioned opt-in reports rederive
their complete graphs; legacy defaults remain unchanged. Candidates do not
establish execution, interrupt/routine closure or immutable RAM contents.

The opt-in [stack-value policy and resident composition](RESIDENT_FAR_CALLS.md)
extend that boundary. The analyzer tracks only stack cells produced by analyzed
instructions, retaining generating source identities and using known RTS words
to derive current-MPR destinations. Reconstructed transfers remain distinct
from original matched returns. A fixed aggregate symbolic-cell bound limits
state storage. No caller-supplied skipped-effect summaries are accepted.
Resident bundles copy selected bytes from one closed snapshot with exact machine
and media provenance; they must be disjoint from every alternative CD group.
Preparation verifies that resident machine against the target consumer, while
managed module/archive paths preserve and revalidate its complete member graph.

The opt-in [known-vector policy](RAM_CD_VECTORS.md) adds authenticated pointer
reads to that stack-values engine. Explicit canonical physical ranges bind each
byte and its source provenance; writes that may intersect any vector stop
analysis. Unknown indices and unbound bytes remain frontiers. Candidate edges
do not replace dynamic indirect JMP operations or establish temporal residency.

## Isolated first-run backup memory

The Python save-session layer can select an [explicit formatted seed](BRAM_SEEDS.md)
for an absent namespace. Existing valid saved bytes take precedence under either
initial policy, while invalid envelopes remain errors. Requested policy, actual
seed origin/digest and prior committed-save digest stay separate. The configured-run interface requires qualification and an orderly stop before
publication; direct session callers retain responsibility for qualification. This adds no
runtime formatting service, state fields or checkpoint portability.

## Audited build evidence for continuation

Continuation's operation-local input epoch also retains successful exact-SDK
lowering proofs. The first request regenerates and compares the complete module;
reuse requires fresh raw graph, generated-member and SDK checks, followed by a
final raw seal. Only the small proof is retained. Package/compiler/dependency,
checkpoint, journal and permit admission remain independent and repeated. The
capability ends with the operation; no persistent lowering cache or cross-SDK
checkpoint compatibility is implied. See [measurement and scope](PERFORMANCE.md#operation-local-lowering-proofs).

The [checkpoint continuation reader](CHECKPOINT_CONTINUATIONS.md) distinguishes
cache evidence from the recoverable producer's sealed envelope. Recovery
admission binds its durable metadata, successful attempt, original root and
controlled build options/environment before auditing the nested compiler and
compiled dependency closure. It rechecks metadata after the audit. This does
not change guest state encoding or authorize older SDK packages.

## Offline checkpoint diagnostics

Offline [checkpoint BRAM diagnostics](CHECKPOINT_BRAM.md) run in the exact source
consumer executable. Its normal identity computation precedes host/device
creation; canonical typed admission decodes into private state, validates the
CD/F7 layout and copies exactly 2,048 bytes without live restore or retirement.
Schema-1/ABI29 and normal save restrictions remain unchanged. The source package
must already include the capability; rebuilding cannot admit its old states.

[Typed checkpoint inspection](CHECKPOINT_INSPECTION.md) uses the same offline
producer boundary for schema-1 and bound enhanced schema-2 state. Ordinary
restore and reporting share recipe cursor/joypad/adapter validation. Canonical
HOST encoding is shared with the unchanged file writer. Comparison freshly
re-admits each source and can project exactly four named CPU tier counters on a
private copy before canonical CORE encoding; every other field stays exact.
Equality is diagnostic only and supplies no cross-package restore authority.

## Port rendering layers

[Immutable rendering helpers](PORT_RENDER_LAYERS.md) compose caller-owned index
planes into RGB, visible-sprite masks and underlays, and sample explicit decoded
tilemaps with signed scroll and clipping. They never derive historical layers
from live guest memory or perform device accesses. A consumer qualifies its
original-resolution RGB using the existing reconstruction gate before selecting
an enhanced frame. Guest sequence/epochs govern deterministic effects and reset
history after checkpoints; these host buffers add no serialized state or ABI.

[Desktop RGB effects](PRESENTATION_EFFECTS.md) use the completed frame's own
timestamp, sequence and presentation epoch. Current CPU ticks remain separately
available to consumers. Host-only softness and bright-value persistence run before
the existing scaler/shader; repeated redraws reuse their result and discontinuities
clear history. The zero/zero path retains ordinary presentation without RGB-history
allocation. No guessed current-register clock/chroma history is exposed.

The [burst border correction](BURST_COLOR.md) changes only VCE color selection
for frame-latched burst. Nonburst CR-disable behavior, raster decisions and guest
timing remain intact; cross-core differences are explicit.

## Consumer gameplay adapters

An optional authored C++ adapter uses a closed source/manifest/header graph,
structured initial settings and exact pre-execution source identities. A shared
retirement hook applies expected-value RAM/register transactions after successful
scalar or native-span instructions; guest clocks and original instruction
accounting are preserved. Adapter state belongs in a bounded host-owned span.
Enhanced schema-2 HOST checkpoints bind its mode/settings/source and state;
pristine schema-1 files and canonical CORE remain unchanged. This is a trusted
consumer extension, not a C++ sandbox or game-specific runtime service.
Original discovery/capture and cross-package adapter continuation are excluded
from v1. See [contract and limits](TITLE_ADAPTERS.md).

Adapter-free hosts preprocess out pending-hook state and before/after adapter
callbacks. Compiled adapters read their immutable mode once at startup, including
across checkpoint restore. Guest retirement, reference execution, diagnostics and
checkpoint bindings are unchanged. The host benchmark checks this separately
from core-dispatch performance.

Project verification can reuse admitted derivations inside an explicit
operation-local epoch. Every reuse and successful scope exit checks all raw
bindings, closed graph membership and complete SDK identity; package/compiler/
dependency/permit checks remain independent. No validation capability survives
the operation. RAM write derivation separately freezes validated machine geometry
and checks it again before return, replacing redundant per-byte full validation.



## Consumer-owned loader and player setup workflows

[Loader workflows](LOADER_WORKFLOWS.md) run real guest routines with explicit
group selectors, CPU/RTS-frame assistance and instruction-boundary return/work
limits. Independent and cumulative passes retain every original call and closed
RAM snapshot; identical source graphs share a library member. Candidate
derivation stays separate from genuine captured work. Feedback preparation
composes captures/history into a fresh pinned consumer without editing its
original inputs. Numeric game knowledge stays outside the shared runtime.

Optional immediate-body sharing reads guarded live operands for exactly admitted
variants; full source guards and catalogue identity remain unchanged. Git-free
source kits carry verified SDK bytes and their exporter pin; optional explicit
compiler trees retain files, permissions and notices. Player setup verifies its
supplied media, executes actual guest discovery and compiles a final native
package, whose execution still needs qualification.

The header-only guest rewind timeline uses encoded checkpoints and reversible
XOR/run-length deltas under exact context, byte and frame limits. Hosts own input,
presentation/audio resets and observer epochs. TCP instruction windows/CPU seeds
are host developer policy. ABI 29 and checkpoint encoding are unchanged; no
wildcard future-code admission, HLE firmware service or general loader closure
is introduced.

Desktop pacing uses a clock-injected host policy. Missed completed-frame
deadlines rebase its wall-clock anchor instead of creating catch-up bursts into
the bounded audio queue. Its timing diagnostics are presentation metadata;
guest clocks, PCM generation and canonical checkpoint state are unchanged.

Schema-2 state routes add explicit checkpoint boundaries and long input pulses,
split into protocol-bounded frame requests on one persistent connection. Optional
client profiling distinguishes durable journal costs from send/reply envelopes.
No implicit captures, memory edits, new wire commands or guest ABI changes are
introduced. [Scenario example](../examples/state-routes/README.md)

The read-only [native extension comparison](NATIVE_EXTENSIONS.md) reconstructs
both original catalogues and compares full identities and explicit policies.
It never authorizes checkpoint migration. Exact package restore remains the
default. A separate [continuation admission](CHECKPOINT_CONTINUATIONS.md)
verifies same-SDK audited packages, compiler closure, regenerated code, media,
recipes and complete additive membership before issuing a startup-only permit.
The source checkpoint stays unchanged and imported state/counters remain exact.

[Offline CD declarations](CD_LOADS.md) are a distinct static source class with
immutable ISO/CUE/CHD media and TOC/decoder bindings. Explicit direct-copy load
groups derive full instruction identities from cooked sectors and canonical RAM
placement. They compose with genuine history without inventing live epochs or
retirement hits. Catalogue format 5, preparation and managed archives preserve
their numeric graph and external media closure. Automatic file-table recovery,
relocation/decompression and general routine traversal remain unsupported.

## Paused RAM overlay source graphs

[Observed disc origins](DISC_ORIGINS.md) add opt-in host diagnostics that follow
byte-preserving guest transfers from CD DATA IN into RAM. The observer operates
on scalar native/interpreter calls, clears unsupported register ancestry, and
invalidates overwritten storage. Checkpoint restore starts a new tracking
epoch. Diagnostic offsets remain separate from native dispatch authority and
from the paused-source graph.

Origin-selected overlay epochs bind repeated paused origin reports to the RAM
snapshot. Caller-supplied disc ranges select eligible RAM bytes. Admission
recomputes that selection and rederives the complete candidate graph with its
explicit entry points. Its versioned artifact tree travels with the epoch
through composition, native emission and consumer preparation.
[Origin-selected discovery](DISC_ORIGINS.md#select-overlay-discovery-from-disc-origins)

[Live overlays](LIVE_OVERLAYS.md) add a third source class alongside boot-image
declarations and retired observations: closed repeated RAM responses plus equal
paused statuses, caller-bound package and exact machine/media hashes. The reader
rederives conservative PC/MPR/source-qualified candidates from explicit ranges
and entries. Multi-epoch libraries preserve byte variants and every original
witness; source guards still check live fetches. Preparation, catalogue format 4
and managed archives bind the entire graph. No runtime/ABI 29 change, synthetic
capture hits, remote-peer authentication or loader/sector inference is implied.
General indirect/interprocedural and asynchronous IRQ closure remain open.

## Independently verified declaration members

[Declared source sets](SOURCE_SETS.md) combine exact numeric members from
compatible boot assets into one guarded native module. Each member retains its
own source role, raw-file hash and mapping contract; media stays external.
Preparation, descriptor checks and managed archives bind the complete numeric
graph. Optional observation history retains its original execution provenance.
Paused RAM source candidates are now available through [live overlays](LIVE_OVERLAYS.md);
loader attribution and general closure remain open. Runtime ABI 29 is unchanged.

## Declared RAM payload and firmware sources

The explicit [boot-source format](BOOT_SOURCE_DECLARATIONS.md) now admits standard
RAM payloads and Standard/Super System Card ROM through the same declaration,
emission, preparation and verification interfaces. Raw offsets, source-role and
load/profile bindings retain complete PC/MPR/physical/code identity. WRAM mirrors
and the Super RAM aperture are explicit; changed live RAM still meets dynamic
source guards. Old ROM declarations and ABI 29 remain unchanged. Automatic live
CD overlay recovery remains a separate gap; explicit composition is covered above.


## Synchronous BRK/RTI derivations

The opt-in [software-interrupt policy](SOFTWARE_INTERRUPTS.md) extends memory-flow
facts through proven BRK vectors and balanced protected three-byte RTI frames.
It preserves partial saved status, nested caller provenance and current return
MPR/selector/source identity. Optional SF2 mapper facts compose explicitly.
Readers rederive every witness; omission preserves previous policy bytes.
Runtime lowering/ABI 29 are unchanged. This does not establish asynchronous IRQ
closure or support modified/unmatched frames.


## Bounded ROM candidate derivation

[Static discovery](STATIC_DISCOVERY.md) now connects source-qualified seed entries
to the existing declaration compiler interface. It walks direct control flow and
known TAM transitions inside explicit decoded-ROM ranges, with conservative
call/return and mapper-write barriers. Full selector/MPR/source context remains
part of each state; joins can retract candidates based on superseded facts.
The closed derivation graph is recomputed independently of its stored hashes.
Declared-only consumers bind expanded roots normally. Opt-in discovery consumers
also own and rederive the exact seed/roots/report closure through preparation,
build inputs and managed archives, without a duplicate roots file or ROM copy.
No interpreter work or observation provenance is manufactured by analysis. See
[discovery consumer contracts](DISCOVERY_CONSUMERS.md).

The optional ROM-vector policy adds separately allowed data ranges for indirect
JMP pointer reads. A full-word immutable ROM pointer, with known X for indexed
mode, can add a candidate edge under the current mapping. Both read addresses and
source offsets remain in the rederived graph. Unknown indices, writable pointers
and mapper hazards stop explicitly. Existing default-policy artifacts stay
unchanged. Runtime generated jumps retain dynamic bus reads and ordinary target
source guards; analysis never replaces them with a hardcoded target.

The optional [synchronous call policy](STATIC_DISCOVERY.md#optional-synchronous-call-policy)
adds calling-frame/depth states for selected balanced JSR/BSR/RTS paths, using the
current return mapping and physical WRAM stack aliases. Unsafe stack effects
remain frontiers; generated operations retain actual dynamic stack accesses.
Expanded declarations deduplicate instruction views independently of calling states.
This is candidate analysis, not interrupt recovery or a proof of routine closure.

The optional [ROM table policy](ROM_TABLES.md) expands unknown-X indexed indirect
ROM vectors over the complete eight-bit domain. Each pair and conditional target
retains full source/mapping identity; both data reads require explicit ROM-vector
permissions. Distinct source-view and expanded-call-state bounds stop whole tables.
Per-edge X facts join conservatively. Existing graph rederivation and consumer
closure retain the exact evidence; generated operations still read dynamic pointers.
Default/known-vector/call-only policies and runtime ABI/state payloads are unchanged.

## Declared and observed compiler inputs

[Declared roots](DECLARED_ROOTS.md) add a supported, source-qualified static input
alongside histories. `declarations.load_compilation` rederives each instruction
from an exact raw HuCard image, explicit board/header/encoding, mapper selector,
logical PC, all eight MPRs and every decoded-ROM byte offset. It composes the
full-identity union without inventing observation hits. Each row is one explicit
instruction; CFG/routine reachability remains not inferred.

`emitter.emit_declarations` shares direct translated operations and source guards.
Typed manifests, catalogues, descriptors and managed archives bind declarations,
the immutable boot image and any original history independently. Pure declarations
have no synthetic history. Emission, successful compilation and actual execution
remain separate evidence. Existing observed-only generated artifacts, runtime
ABI 29 and guest checkpoint encoding are unchanged.

## Validated caller-owned launches

[Launch planning](LAUNCH_PLANS.md) shares build/package admission with normal
consumer execution, returns bound argv and rechecks its package before handoff.
It does not start a host or reserve outputs. Callers own process/stream/TCP
closure and actual qualification; current content checks provide no file lock.
The reference adapter independently retains negotiated HTTP version/session
headers after strict admission; this changes no guest CPU or checkpoint state.

The additive paused `read_memory_block` host command extends read-only inspection
to 64 KiB requests; legacy reads/writes remain 256-byte operations. Complete bank
preflight and stored peeks preserve guest clocks, device state and generations.
The [native CD workflow](NATIVE_CD_WORKFLOW.md) covers authentic firmware/CD overlay
execution and exact-build qualification. Guest state/ABI 29 remain unchanged.

## Exact guarded helper sharing

The opt-in [shared emission layout](SHARED_EMISSION.md) splits each complete MPR
context into 64-byte logical-PC ranges, deduplicates only entire equal ordered
PC/physical-fetch/encoded-byte row sets, then packs unique helpers into C++ units.
The entry retains full MPR/context membership; helpers retain every source guard
and operate against live CPU/bus mappings. Identical bytes in a different physical
source or partially overlapping range do not authorize a merged context.
Catalogues rederive membership/sharing/packing independently. Original input
provenance remains intact, and emission/build counts remain distinct from execution.
Balanced/stable layouts and runtime ABI/state payloads retain their contracts.
Shared packing is not the stable managed-rebuild/native-span interface.

## Execution model

```mermaid
flowchart TD
  Image[User-supplied image] --> Media[Read-only media frontend]
  Media --> Snapshot[Pinned memory snapshot and MPR mapping]
  Snapshot --> Decode[HuC6280 decoder]
  Decode --> CFG[Bounded CFG and unresolved-edge report]
  CFG --> Emit[Direct C++20 emitter]
  Emit --> Compiler[Host C++ compiler]
  Compiler --> Native[Guarded native dispatch]
  Native --> Bus[Shared guest state and bus]
  Native -->|mapping or byte guard miss| Fallback[Interpreter or explicit unsupported exit]
  Fallback --> Bus
  Bus --> Profiles[IRQ/timer, video/DMA, CD transport, audio control and joypad]
  Profiles --> Inspect[Bounded current-state RGB inspector]
  Profiles --> Video[Guest-dot palette and scanline history]
  Video --> Frames[Bounded completed RGB frames]
  Frames --> Host[Optional SDL3 desktop presentation]
  Host --> Input[Keyboard and gamepad snapshots]
  Input --> Bus
  Dev[Opt-in loopback development client] --> Control[Bounded main-thread TCP control]
  Control --> Input
  Control --> Frames
  Control --> Host
  Profiles --> Audio[Guest-clock digital PSG / ADPCM / CDDA mixer]
  Audio --> AudioQueue[Bounded stereo PCM queue]
  AudioQueue --> AudioHost[Optional SDL playback / explicit WAV capture]
  Bus --> Capture[Opt-in retired instruction identities]
  Capture --> Emit
  Capture --> History[Content-addressed observation history]
  History --> Emit
  Media --> Roots[Source-qualified numeric instruction declarations]
  Roots --> Union[Typed declared and observed identity union]
  Roots --> Walk[Bounded source-qualified ROM discovery]
  Media --> Walk
  Walk --> Union
  History --> Union
  Union --> Emit
```

The compiler translates guest CPU operations; it does not remove the need
to model video, audio, CD, interrupts, and their timing. The target is a
static-first hybrid framework: ahead-of-time code where its identity and
semantics are established, an accurate interpreter for unseen code, and
optional native service/presentation replacements with explicit contracts.

The SDL desktop host consumes completed RGB frames from the VDC or a native
port renderer. Its scaling, viewport and optional GPU pass run after guest
rendering. [Presentation contract](DESKTOP_PRESENTATION.md)

Desktop consumers can link a port renderer with a read-only completed frame,
frame sequence and side-effect-free physical memory inspection. The port owns
scene composition and can defer to the original image. The host re-renders
after checkpoint restore and serves the final image through TCP presentation
readback. State serialization and guest RGB capture retain the VDC path.
[Authored example](../examples/widescreen/README.md)

Desktop [input profiles](DESKTOP_INPUT.md) map keyboard and enumerated gamepads
to all five guest controller slots. Bindings are caller-owned host configuration,
not serialized guest data. [Display previews](DESKTOP_PRESENTATION.md) retain a
prior windowed extent and revert unconfirmed changes from host wall time. Shader
parameters change only presentation uniforms. The optional [presentation history
gate](PRESENTATION_HISTORY.md) checks original-size reconstruction and explicit
scene/view/epoch/clock continuity; it does not infer actors or schedule frames.
Consumer callbacks receive guest ticks and a host epoch advanced after restore
or successful changed-byte debug edits. No CPU/Bus ABI or guest codec change.

Port cameras can use fixed aspect ratios or size their view from the current
drawable and port-defined room bounds. A resize redraws the camera from the
current read-only state. Frame publication owns pacing and input pulse aging.
The loopback development server lets a paused desktop driver request a window
size and read back its actual drawable. [Resize contract](DEV_SERVER.md)

The interpreter implements 234 opcode encodings and traps the 22 reserved
slots explicitly. Device coverage, bus phases and broader independent
qualification remain incomplete, so the complete correctness floor is not
yet established.

There is no LLVM backend dependency. C++ output gives contributors readable
translations, ordinary compiler diagnostics, and portable host optimization.
An optimizing block IR/backend can follow measured needs without replacing
media, analysis, bus, or validation interfaces.

## Offline discovery interfaces

The supported [consumer preparer](PREPARE_PROJECT.md) admits an explicit machine
and media recipe, retains supplied observations in a self-contained
[observation history](OBSERVATION_HISTORY.md), emits translated operations and
pins the descriptor and exact SDK. Pure declarations need no history. It neither
launches the guest nor reports compilation/execution evidence.

Histories retain original captures in digest-named files and a recomputed sharded
catalogue. Full PC/MPR/source identities, mixed per-input provenance and additive
selection stages stay separate from execution. Complete graph bindings participate
in consumer verification, build/cache/recovery closure and managed generation archives.
The inline formats remain supported with their original limits.
An opt-in [extended observer/history-v2 profile](EXTENDED_CAPTURE.md) preserves
full identities with larger bounded catalogues and framed original captures.
History schema 3 additionally retains up to 4096 exact raw originals and 4096
selection stages, with an 8 MiB index and 1 MiB catalogue lines. It preserves
mixed per-input provenance and stage winners without capture compaction; v2's
1,048,576 identities, 4,194,304 selected contributions and 128 GiB aggregate raw
transport remain unchanged. V1/v2 and inline-profile defaults stay unchanged.
It changes host tooling, not CPU/device semantics or guest checkpoint encoding.

Consumer evidence has a host-side file boundary: `snapshots.SnapshotStore`
binds the bytes it parses, streams explicit artifact graphs and revalidates
content at process/output boundaries. `qualification.EvidenceGraph` and its
role ledger admit explicitly specified receipts and carried reviews without
rewriting their contracts or producer references. Consistency output does not
establish native execution or game qualification; those validators remain in
the consumer. See [evidence helpers](EVIDENCE_HELPERS.md). These file snapshots
do not change guest checkpoint serialization or runtime ABI.

Offline native discovery now has an independent declared-membership layer:
`native_catalog.load_native_catalog` authenticates an observed manifest, its
original capture/profile and listed generated artifacts under an explicit
selection contract. `native_gaps.report_native_gaps` joins full identities
while keeping input ABI/origin/hit counts separate. It neither imports a
consumer SDK nor qualifies generated semantics or a linked binary. See
[native gap reports](NATIVE_GAPS.md). The [isolated RomAtlas comparison](ROMATLAS_REFERENCE.md)
adds separately pinned decoder/core evidence, without a runtime dependency.

## Cartridge and System Card startup

ABI 29 adds an explicit `synthesized|captured-q` CD subchannel selection.
Supported original CHD P–W data stays distinct from absence and synthesized
TOC position. Captured Q uses CRC validation and retained ADR-1 state, with
profile/latches serialized in exact-build checkpoints. It does not change
the existing BRAM port into a subchannel FIFO. See [CD subchannels](CD_SUBCHANNEL.md).

ABI 28 adds an explicit CD drive timing selection to the shared transport.
`fixed` retains the existing deterministic deadlines; opt-in `gear-distance`
uses bounded rational seek geometry and separates physical seek from playback
readiness. The profile participates in recipe identity and checkpoint
configuration. It changes guest deadlines, not host presentation cadence.
See [CD timing](CD_TIMING.md) for the calibrated domain and reference limits.

ABI 18 adds an explicit base HuCard profile and ROM-bank map to the bus.
`--hucard-reset base ROM STEPS TICKS tier` decodes only the declared header and
byte order, configures ROM/WRAM/base devices without CD/ADPCM/BRAM, then reads
the actual cartridge vector. Selected mirrors resolve storage while source
identities retain original physical addresses. No mapper or region is inferred
from a game checksum. See [HUCARD.md](HUCARD.md) for the compatibility map,
consumer recipe and unsupported boards. Existing System Card startup remains
a separate recipe with its original initialization contract.

ABI 20 adds an opt-in Arcade Card Duo expansion to Super System Card startup.
Its 2 MiB RAM is accessed through four side-effecting data ports, not normal
guest RAM aliases. Native source peeks and debugger RAM operations refuse its
mapped windows; ordinary native data operations use the device through the
bus. See [ARCADE_CARD.md](ARCADE_CARD.md) for protocol and capture limits.

The snapshot/IPL runner and reset-vector boot are distinct entry recipes.
`--system-card-reset standard|super BIOS STEPS TICKS tier` maps an explicitly
selected System Card, configures devices, attaches read-only media/BRAM inputs,
then starts the CPU through the actual ROM reset vector. It supplies no game
payload or guessed firmware service. Consumer schema-1 `[boot]` is mutually
exclusive with `[payload]`; both retain exact module/tool/input pins.

The memory profile mirrors 256 KiB ROM across cartridge banks, overlays
192 KiB RAM only for Super hardware, supplies 64 KiB CD RAM and base work-RAM
aliases, and preserves original mapped source identities. A one-shot startup
API requires pristine setup and zero device clocks. The host's deterministic
zero-seed policy is explicit; undefined hardware state, reset-pin phases and
warm reset are not inferred. BRAM is blank/unformatted or an explicit seed,
never automatically formatted. See [SYSTEM_CARD_BOOT.md](SYSTEM_CARD_BOOT.md).

## Source identity and address translation

The HuC6280 has a 16-bit logical PC and eight MPRs mapping 8 KiB pages into
a 21-bit physical space:

```text
physical = (MPR[logical >> 13] << 13) | (logical & 0x1fff)
```

The decoder translates **each fetched byte** independently, including fetches
that cross an MPR page or wrap from `$FFFF` to `$0000`. Zero-page operands
refer to logical `$2000..$20FF`; stack accesses use `$2100..$21FF`. They are
not ordinary 6502 `$0000` and `$0100` accesses.

**Implemented dispatch identity:** logical PC, the complete MPR snapshot,
and exact instruction bytes at their recorded physical locations. Generated
code checks mapping and bytes on every step, then executes literal C++
operations. A guard miss returns to the dispatcher before modifying state.
Source peeks never read MMIO devices. This deliberately conservative design
supports one mapping context for CFG-derived modules. Observed-code modules
support multiple complete MPR contexts and exact byte variants at the same
logical PC. Context dispatch packs all eight MPRs, then selects a logical page
and partition. Within a PC, one pure opcode peek chooses the instruction
length; each operand byte is peeked once and packed into an injective key of
at most 48 bits. The exact key selects translated operations, sharing identical
bodies where their retirement is also identical. Unknown or unreadable bytes
miss before `begin_instruction`; no guard miss mutates guest state.

Observed modules default to a 256-identity partition target. All variants at
one logical PC stay together, so an individual group can exceed the target.
The entry source dispatches to independently compiled parts through a generated
header; it never includes another `.cpp`. CMake pools a module object library
by canonical entry/manifest path, allowing both hosts to share one compile.
The manifest pins every translation unit and generated header. The consumer
interface verifies these files in build/run bindings, and CMake rechecks their
hashes on configuration and tracks them as configuration dependencies.
Legacy single-source manifests remain accepted. Source/runtime rebuilds are
required after a tool update; current ABI 29 does not accept ABI-12 through ABI-28 binary objects.

Opt-in [stable emission](STABLE_EMISSION.md) uses one part per full eight-MPR
mapping and fixed 256-byte logical-PC range, with local deterministic names.
Unrelated additions leave existing part bytes unchanged. The balanced default
retains its prior output. Stable mode preserves the same exact per-step guards
and may produce more small units.

Opt-in [native spans](NATIVE_SPANS.md) add a generated entry for multiple
retirements within a stable part. The existing single-step entry stays intact.
Each instruction retains exact full-MPR/source guards, device clocks, sampled
IRQ handling and host capture/input/presentation callbacks. Explicit span
objects/function pointers hold boundary state and telemetry; no ambient execution
mode or `Cpu`/`Bus` layout changes are introduced. CMake enables the additive
entry only for manifests declaring its protocol. Hosts default to the legacy
single-step path, and performance qualification must compare against that path.

Opt-in [interpreter reference windows](REFERENCE_MODE.md) use an explicit host
execution policy and preserve the bool dispatch API. The production host bypasses
generated code and native spans for reference runs, recording zero new native
work and actual interpreted retirements. Initial selection precedes all dispatch
and capture; subsequent bounded TCP segments retain the irreversible policy.
Capability-bound fingerprints require the same enabled build/recipe, with no
checkpoint identity rewriting. Captures retain per-input policy provenance.
CPU/Bus layout, checkpoint encoding and runtime ABI 29 remain unchanged.

The [recoverable build producer](BUILD_RECOVERY.md) seals its complete input
contract before configure, then the effective generated CMake/Ninja model and
actual completed object/dependency groups as bounded hash-linked deltas.
Durable admissions keep missing-object rebuilds invalidated across interrupted
attempts until a replacement delta commits. Resume keeps only content-verified
sealed objects, rebuilds unsealed work and freshly links the package. On the
supported Windows x64 LLVM-MinGW/Ninja profile, atomic process-job assignment
and a separate lease-holding guardian prevent recovery from racing orphaned
compilers. Unproven cleanup quarantines the directory. The resulting receipt
proves compiled-artifact continuation, not guest execution; no runtime ABI or
cross-build guest-checkpoint exception is introduced.

The [managed rebuild producer](INCREMENTAL_BUILDS.md) owns a private module,
normalized descriptor and same-directory build. Before reusing objects it
checks retained build/module bytes and timestamps plus the unchanged toolkit,
toolchain, SDK and non-module input contract. It preserves unchanged artifacts,
reconfigures/audits the effective CMake/Ninja graph, rebuilds and rechecks actual
dependencies. Immutable generation receipts record build work separately from
execution. Interrupted updates block official reuse/run until a new workspace
is created. This is an opt-in Windows LLVM-MinGW/Ninja producer, not a runtime
overlay cache or a change to guest semantics/ABI.

RAM writes and loader writes also advance per-bank generations. The initial
dispatcher does not use generations as a shortcut: byte checks remain the
authority. Future block-level guards must invalidate aliases and exit on a
write that can change a later instruction in the active block. A different
overlay occupying the same bank and logical PC is a different translation.

**Implemented exact consumer-package cache:** the opt-in Windows x64
LLVM-MinGW/Ninja producer hashes declared compiled input trees and freshly
configures CMake before lookup. The effective File API/Ninja build model
participates in the key. A hit restores a checked executable/DLL package,
skipping consumer compilation/linking while issuing a fresh build receipt;
execution qualification remains separate. See [BUILD_CACHE.md](BUILD_CACHE.md).

**Planned runtime-module cache identity:** source content digest, load/relocation recipe,
relevant MPRs, entry offset, generator revision, runtime ABI, compiler/options,
and host target architecture. A DLL filename or PC alone will never identify
a trustworthy cache entry. Runtime-loaded modules and persistent caches of
independently loaded native overlays are not implemented yet.

## Compiler frontend and IR

[Observation profiles](OBSERVATION_PROFILES.md) retain hash-verified original
captures with their ABI/origin metadata. Version 1 sums every original
contribution. Opt-in version 2 preserves that full historical accounting while
a deterministic stage ledger selects baseline contributions and later new
identities for translation. Existing stage winners survive further extensions.
Selected totals and omission counts stay separate from original history.
Every omitted input row still undergoes complete admission, and the existing
raw-byte/input/identity/serialized bounds remain. Emission and consumer binding
reconstruct the selected catalogue; composition does not assert execution or
introduce a runtime module/checkpoint migration.

| Component | Current contract |
|---|---|
| `media.py` | CHDv5 metadata, bounded hunk reads, MODE1/RAW user sectors, ISO and supported IPL extraction |
| `cue.py` | Bounded BIN/CUE layout, MODE1/AUDIO reads, component pins and complete-image identity |
| `cartridge.py` | Explicit base HuCard input decoding, ROM mirror map and reset-vector source snapshot |
| `analysis.Snapshot` | Explicit MPRs, physical byte ranges, entry points and per-segment SHA256 pins |
| `isa.py` | 256 explicit encoding slots; decoded length, physical fetch locations, mode and direct target |
| `analysis.analyze` | Legacy single-mapping graph or opt-in proven-MPR contexts, typed edges and bounded unresolved work |
| `emitter.py` | Direct translated C++ for supported instructions; per-step guards and ABI assertion |
| `reference_trace.py` | Bounded code-free boundary traces, named comparison scopes and first divergence; independently built reference engines |
| `irq_trace.py` | Opt-in raw calls and explicit post-IRQ retirement groups; preserves split IRQ/block-continuation calls and original-engine disagreements |

Snapshot schema 1 is TOML. Analysis schemas 1 and 2 are JSON inspection
formats, not stable external plugin APIs. Branches retain both edges.
Legacy schema 1 retains callee and return-site edges; this is code-discovery evidence,
not proof that a callee returns. Indirect jumps, stack returns, interrupts,
missing bytes, mapping changes, unassigned opcodes and instruction limits
stay explicit. Overlapping instruction interpretations block native emission.
That restriction belongs to speculative CFG discovery. An observed-code module
may retain overlapping interpretations that each actually retired, guarded
independently; it infers no intervening control-flow edges.

Legacy schema 1 stops at TAM. Opt-in schema 2 follows proven constant mapping
changes, including executing-page remaps, with full MPR-qualified graph nodes
and exact source guards in direct C++ output. Register facts merge
conservatively; unknown mappings, indirect targets and callee return mappings
stay unresolved. Discovery facts are not runtime assumptions or execution
evidence. See [STATIC_ANALYSIS.md](STATIC_ANALYSIS.md) for bounds and contracts.
General interprocedural recovery and jump-table annotations remain future work.
An opt-in observer now records bounded retired identities with native/interpreted
hit counts for offline direct translation; see [CODE_CAPTURE.md](CODE_CAPTURE.md).
Capacity loss and unreadable source are explicit. Captures contain code bytes
and stay private, including firmware observations. Never scan every disc byte as presumed executable
code or invent indirect targets to inflate coverage.

Implemented [observation profiles](OBSERVATION_PROFILES.md) compose complete
original captures from supported ABI epochs without manufacturing a combined
execution capture. Exact raw inputs are embedded and hash-verified; union
identities retain PC, all eight MPRs and instruction bytes, with checked
per-input contributions. A shared guarded emitter translates this catalogue
for current ABI 29 while recording original input ABI/origin metadata separately.
Profile validation reconstructs the union; historical hit sums are not fresh
retirement evidence. The single-capture interface remains available.

Optional consumer `module.observation_profile` admission now binds the exact
profile file and checks reconstructed original metadata and source-selection
counts against the hash-pinned module manifest. Build/run receipts retain the
profile identity; managed generations copy and archive its raw bytes. This
strengthens provenance retention without claiming independent C++ derivation
or historical execution authentication. Existing unbound descriptors remain
compatible; opting in changes the exact checkpoint context. No guest ABI,
checkpoint schema or runtime/CMake change is involved.

## Consumer interface

Consumer TOML schema 1 pins ABI 29, a complete tool revision and exact relevant
source-tree digest, module source/manifest hashes, input hashes, the initial
load/MPR recipe and explicit runtime profiles and execution limits.
`python -m pcerecomp.project` verifies these identities, builds through
`pce_add_consumer` and records the actual native/interpreted work and host result.
Build and execution receipts are separate; changed source, inputs, executables
or packaged dependencies invalidate a retained build. A revision override never
overrides source bytes. No dependency download or owner save write is implicit.
Windows builds package selected linked runtime DLLs beside the executable.
The shared host retains the `pce-dev-1` frame/input interface.
An authored example needs no game data. See [CONSUMER.md](CONSUMER.md).

## Runtime boundary

`Cpu` owns registers, flags, logical PC, MPRs, the dedicated TAM/TMA transfer
latch, simulated cycle/tick counts and separate execution counters.
`Bus` owns physical storage, bank kinds and
write generations. Guest calls use the guest stack; they are not blindly
replaced by host calls. This preserves stack manipulation and observable
return addresses when future instructions are added.

RMB/SMB, all eight push/pop instructions and every encoding of the supported
load/store/logical/arithmetic/comparison, shift/rotate, INC/DEC and indirect
JMP families, all five block transfers, bit-test/bit-branch operations, RTI,
IRQ entry, BSR and TAM/TMA have explicit
[CPU contracts](CPU_SEMANTICS.md), including PHP/PLP status, T-mode memory
destinations, decimal flags and pointer wrapping. These operations retain
the normal per-step source and mapping guards.
Indirect JMP resolves its current pointer at execution time; analysis keeps
its edge unresolved and makes no speculative claim about the destination.
The transfer latch persists through ordinary bus traffic; general I/O open-bus
state is separate and retained by the IRQ/PSG profile. The latch first required ABI 2;
ABI 13 added digital synthesis, decoder and bounded audio-output state.
ABI 14 additionally stores each PSG channel's held DAC output. ABI 15 owns
the guest CDDA source and sample latch. ABI 12 added continuous video.
The bus owns IRQ/timer state, palette/DMA,
PSG/ADPCM/CDDA functional state, controller types, sampled buttons,
SEL/CLR, tap slot, extra bank and output latch, alongside CD TOC metadata,
bounded sector responses, provider ownership, independent load deadlines,
auto-ACK, synchronized video and clocked transport. CPU state also records
completed native/interpreted block instructions and their payload bytes; the
bus supplies explicit block-aware accesses and non-retiring clock progress.
Regenerate old modules and rebuild consumers together.
TAM retires before the next dispatch uses the updated mapping. A captured
matching context may continue natively; an unmatched context yields before
guest mutation.

Block transfers execute one bounded instruction (at most 65,536 bytes), with
startup, six-cycle byte chunks and closing clocks synchronized to devices.
Deadlines are checked before effects; a started block finishes even if it
crosses the deadline. IRQ levels accumulate during the copy and are checked
at the completed transfer boundary, where IRQ delivery may enter a handler.
There is no suspended partial-block state. Fatal bus faults may leave partial
writes/clocks/stack effects and must not be retried in place. Generated modules
emit their own loops, not interpreter calls. Stack saves occur before six live
operand reads, so aliases and stack-overlapping destinations remain observable.
This is a reference-compatible aggregate cadence, not exact hardware bus phases.
See CPU_SEMANTICS.md for block-specific I/O and the opcode-overwrite difference.

The sandbox maps explicitly selected RAM and treats unsupported device,
unmapped and ROM-write accesses as faults. The standard runner enables the base PC Engine work-RAM mirrors; standalone
buses opt in explicitly. Base HuCard ROM maps use the explicit cartridge profile
described above; explicit SF2 banking and Populous cartridge RAM are also
implemented. Other enhanced boards remain unsupported. The [CD profiles](CD_CONTROL.md) implement idle
control/BRAM, with an additional opt-in clocked command handshake. Volatile
2 KiB BRAM retains its protected/upper-hole semantics. All routing uses the translated
physical bank. `read` now permits device side effects; `peek` remains pure and
refuses both I/O and BRAM source fetches. The headless loader can
explicitly map a supplied raw 256 KiB System Card ROM at physical banks
`$00..$1F`; these banks reject writes. Supplying that ROM enables the clocked
CD transport, IRQ/timer and extended [functional video](VDC.md) and audio-state
profiles. CD selection,
host/drive data latches, REQ/ACK command reception and status/message completion
advance from guest master ticks. TEST UNIT READY and directory/TOC modes 0/1/2
are implemented. Validated TOC metadata provides bounded four-byte DATA IN
responses with manual or timed auto-ACK. READ `$08` streams bounded 2 KiB
sectors through a separately attached read-only provider. ABI 22 adds fixed
NEC REQUEST SENSE and retained error context: expected typed media failures
are recoverable, while source/configuration/host faults remain terminal.
Pending sense survives warm bus reset separately from an active response;
see [CD_SENSE.md](CD_SENSE.md). Original CHD `RW_RAW` subchannels and opt-in
captured-Q replies are implemented with [separate limits](CD_SUBCHANNEL.md). The extended profile
implements D8/D9/DA/DD audio control/position with a guest timeline and fader;
separately enabled PCM output consumes digital CDDA samples. Optional `--toc` attaches metadata
exported from CHD, supported BIN/CUE or single-track ISO and can enable transport without firmware.
Its recorded image hash is exporter provenance, not runtime disc authentication;
the headless process does not open a sector image through that descriptor.
`--disc` opens and hashes an actual ISO/CHD or supported BIN/CUE, derives its TOC and requires exact
identity/geometry agreement if a descriptor is also supplied. The C++ provider
retains at most one 512 KiB hunk. User-data reads refuse audio and gaps;
separate audio reads convert 2,352-byte AUDIO payloads to signed stereo samples.
Stored-pregap playback classification is distinct from raw payload access.
Decode errors and changed sources fault; no full-disc extraction is retained.
Sector loading has an independent guest deadline and one 2 KiB buffer, separate
from command/status and auto-ACK events. The default fixed 1x first-sector
latency omits seek distance; optional `gear-distance` covers calibrated
READ/CDDA seeks. Neither models reset jitter; see [CD timing](CD_TIMING.md).
GOOD status does not establish that a disc is mounted or readable. The
unknown-command policy remains a fault. Explicit `--cd-unknown-status gear-good`
selects the pinned reference emulators' GOOD-response quirk for unrecognized
IDs and counts each use. Known unsupported operations still fault; no unknown
operation is implemented by this policy. Conditional retail evidence using
that policy is not strict-mode or hardware qualification. The explicit
`nec-invalid` policy separately receives a complete NEC-framed invalid CDB
and returns CHECK CONDITION with retained illegal-command sense. Original
reference wire and partial-reset differences remain explicit; see
[unknown CD profiles](CD_UNKNOWN.md). The idle
CD profile remains separately available without transport. VDC ports mirror
through physical `$1FE000..$1FE3FF`; direct ST0/ST1/ST2 writes bypass MPRs.
Untimed buffered VRAM transfers settle synchronously. Clocked profiles now
queue CPU VRAM accesses and wait for modeled access slots, with an explicit
immediate reference profile. The opt-in raster machine
advances horizontal/vertical phases from guest master ticks, generating
VBlank and raster-comparison status events. VCE timing-control writes select
dot speed and frame length. `enable_video()` adds the 512-entry VCE palette
and VRAM/SATB DMA at four VDC dots per copied word, with SATB priority. The
legacy timing-only profile keeps its unsupported palette/DMA boundaries.
The timed bus profile
uses Geargrafx-reference HDR/VDR geometry, rather than an all-zero programmed
display; this remains a deterministic sandbox, not an authentic reset.
Undriven VRAM reads return the retained read-bus word; pure inspection does not update it. Current-state RGB inspection
decodes background tiles and optional SATB sprites into a bounded image without
advancing simulation or generating sprite IRQs. It does not reconstruct
historical scanline/palette state. The additional `enable_continuous_video()`
profile records that history separately: indices are decoded at HDW entry
with BXR/BYR/CR/MWR latches, and each emitted dot uses the live VCE palette.
Two bounded RGB buffers publish a stable image and guest timestamp at VDC
frame wrap. Host reads never advance or consume guest time. This selected
line-buffer reference profile preserves midline palette and between-line
VRAM/scroll changes. The [queued-access profile](VDC_ACCESS.md) models CPU
VRAM contention against display/DMA slots; physical fetch phases and narrow
post-latch rewrites remain unqualified. Device-clock sprite collision and
overflow events are implemented separately from presentation; see
[the base compatibility profile](COMPATIBILITY.md). See [VIDEO_OUTPUT.md](VIDEO_OUTPUT.md). This is not a complete
console reset profile by itself; use the separate [System Card startup](SYSTEM_CARD_BOOT.md).

The opt-in [joypad profile](INPUT.md) routes the full hardware-bank
`$1000..$13FF` window after MPR translation. Two/six-button controllers and
a five-port TurboTap use a deterministic, guest-write-sampled Geargrafx
reference profile, including region/CD-presence bits. Source disagreements
in unusual edge sequences are documented there.
The optional SDL3 desktop host polls keyboard/gamepad state for slot zero;
the guest-write-sampled port protocol is preserved. No turbo generator or
peripheral substitution is implicit.
The optional bounded `PCE_INPUT 1` or explicit extended `PCE_INPUT 2` file applies host button snapshots at the
first instruction boundary at or after each requested guest master tick.
It preserves the controller's existing guest-write sampling; host changes do
not immediately relatch the guest port. This is reproducible input, not a
desktop event backend or a save-state format. The extended file increases only
parser capacity (65,536 events / 4 MiB); it keeps the same event/state fields
and does not establish synchronization with a foreign recording core.

The optional [desktop host](DESKTOP.md) consumes completed RGB images through
a nearest-neighbor streaming texture. Integer letterboxing, resize/fullscreen,
pause/focus handling and keyboard/gamepad mapping belong to this host. Guest
simulation and host presentation share one thread, with separate clocks:
pacing waits against a monotonic host deadline computed from guest master
ticks. VSync is off by default and never paces the guest (see
[display-paced presents](PORT_RENDER_LAYERS.md#display-paced-presents)). A pause or late host resets the pacing anchor; an
unthrottled run skips waits without changing guest cycles, CD deadlines or
rendering cadence. The default build and headless reference path require no
SDL installation. The host uses no owner installation or implicit settings/save
root. An explicit read-only `--bram` image initializes volatile BRAM. A separate
`--bram-out` option can atomically publish a new raw 2 KiB backing-memory snapshot
after successful finalization; it never changes the seed. Checked consumer
sessions own isolated save namespaces, compatibility/checksum validation,
process locks and explicit atomic publication. Guest BRAM accesses, source
guards and default volatile runs remain unchanged. See [PERSISTENCE.md](PERSISTENCE.md).

An additional opt-in [development server](DEV_SERVER.md) runs in either host.
Its listener binds only `127.0.0.1` and exists only when `--dev-port` is
specified. It processes strict newline-delimited JSON at main-thread safe
points, using nonblocking socket polling, one client, bounded request/response
storage and idle/partial/transmit deadlines. No worker concurrently touches
guest state. It exposes status, five held controller masks, network pause,
bounded frame advancement, requested RGB screenshots and orderly quit.
Settled pauses also permit bounded physical RAM/ROM reads, without MMIO
side effects. Separate `--dev-memory-write on` opt-in enables RAM edits with
whole-range expected-byte checks; invalid banks or stale bytes reject the
entire request. Changed bytes advance source generations. Edit counters identify
interventions; test harnesses retain replay journals for assisted tests. There is no host-language evaluation
or file upload.

Network input is a host snapshot ORed with scripts and desktop input; the
guest joypad still relatches on its own control writes. Disconnect releases
network-held buttons. Network and local pause are separate: remote resume
cannot release an owner's local pause. A frame-step target completes at a
normal instruction/host boundary and leaves the network pause engaged. Guest
screenshots copy the last published historical frame; presentation screenshots
use the actual SDL renderer target. One inline RGB24/base64 response carries
pixels and guest publication/current timestamps. The server receives no file
paths; an explicit local client request may create a new PNG/PPM. This is
bounded development control, without CPU-register editing or a save-state interface.

IRQ delivery snapshots eligible request/mask/I state at instruction entry,
then performs mapped stack/vector entry after the operation retires. CLI/PLP
and RTI retain the documented entry-I delay; an acknowledged timer request
must still be asserted at delivery. Devices maintain their own level-sensitive
acknowledgements. Timer periods use master ticks independently of CPU speed.
See CPU_SEMANTICS.md for priority, flags, mapped vectors and sampling limits.
The opt-in [IRQ trace interface](IRQ_TRACES.md) separates original-core call
returns from instruction retirement. Its authored timer suite checks full
CPU/mapping/WRAM states and IRQ vectors against independently compiled Gear
and Beetle cores. It exposes their RTI, mask-race, BRK and raw-B differences;
the existing aggregate runtime policy and ABI remain unchanged.
The [device IRQ suite](IRQ_DEVICES.md) additionally raises VDC DMA/CD sources
through guest software, checks competing-source priority and acknowledgement,
and retains original fixed-wait/IRQ/CD callback clocks. The Standard CD fixture
uses public authored firmware/media loading, with no host IRQ/phase seeds.
Legacy immediate reads remain a separate comparison profile. The separate
[dynamic-stall suite](IRQ_STALLS.md) qualifies IRQ1/IRQ2 assertion and CPU
sampling inside real DMA-blocked VRAM accesses with exact original callback
partitions and independently computed blank-slot clocks. The initial
[active-display suite](VDC_ACTIVE.md) adds stable BG/sprite arbitration and
dual-queue endpoint cases. Further display combinations, midline latch races
and electrical bus phases retain separate limits; fresh retail qualification
for that increment remains deferred.

The [active-display IRQ/checkpoint matrix](ACTIVE_IRQ_CHECKPOINTS.md) separately
checks selected raster/collision IRQ1 and READ-fed ADPCM IRQ2 combinations.
It retains genuine HDW/VDW queue-entry facts, original callback spans and
source/stack/acknowledgement checks with native/interpreted fresh restores.
The original ledger distinguishes IRQ2 during scalar waits, during incomplete
TAI startup and before slow targets. Native aggregate records do not imply
the same event-edge timestamps. No runtime, ABI or checkpoint-layout change
was needed; broader geometry/source combinations and hardware timing remain.

The PSG profile retains six channels' register/waveform/DDA/noise/LFO state
and optionally advances integer oscillator/noise/LFO clocks for a centered
HuC6280A digital profile. ADPCM owns 64 KiB RAM, delayed
read/write slots, nibble consumption, length IRQs and DATA IN DMA. Its event
advancement interleaves with the CD transport at shared guest timestamps;
advancing the transport to the final time first would lose DMA handshake
ordering. CDDA owns play/pause/end/loop positions and seek/playback deadlines,
while the CD transport owns command/status/ACK transitions. The fader exposes
clocked gain state. ADPCM nibble events additionally update the unsigned
12-bit wrapping MSM5205 decoder. The opt-in `AudioOutput` advances those
sources in guest-timestamp order and produces 44,100 Hz signed-16 stereo,
with fixed one-third gains and a bounded 8,192-frame queue.

CDDA owns a canonical guest source cursor and raw/post-fader held samples,
independent of PCM output. Only legacy presentation uses a separate compatibility
cursor. Each consumes all 588 source frames per sector without duplicating or
dropping frames at rounded guest sector boundaries.
The one-sector cache owns no source lifetime. Nonplayable data/gap positions
are silent under the selected Gear profile; actual read/decode faults
remain faults. Existing guest command/seek/IRQ timing remains separate.
New D8 start admission uses validated program-range metadata independently of
PCM readability: a known non-program position preserves the complete previous
audio/head/seek/source state and command epoch, with the controller's separate
GOOD/BUSY rule. Unknown metadata retains the declared approximation. Stored
INDEX 00 readability is not program admission. See [CD_AUDIO_GAPS.md](CD_AUDIO_GAPS.md).

The main thread drains PCM to a bounded SDL stream or explicit new WAV.
Device demand never advances simulation, and the SDL callback cannot touch
guest state. Audio-off disables PCM while preserving the guest CDDA sample clock and latch. The digital mix
does not model analog filtering, reference resampling or original hardware
gain. The optional filtered presentation profile adds source DC blocking,
ADPCM low-pass/gain smoothing and fixed-memory 44.1-to-48 kHz Q30 polyphase
resampling after the unchanged guest-clock source observations. Raw remains
the default reference path. DSP histories and rational phase live behind the
existing opaque allocation; the developer checkpoint codec explicitly retains
them for deterministic PCM continuation. SDL queue clearing does not
clear DSP history, and output-rate conversion never drives guest execution.
Default `gear-v1` source timing emits at `ceil(n*21477273/44100)` and observes
held per-channel PSG DAC values. Positive PSG clocks refresh these values;
waveform-memory writes and DDA-falling transitions have their documented
immediate refresh rules. The explicit legacy timing retains floored sample
edges and analytical DAC observations. These timing choices do not change CPU
retirement or guest device clocks; they change presentation observations.
Per-channel PSG held output was introduced in ABI 14. ABI 15 adds the guest
CDDA cursor, raw/post-fader sample validity, latch side/value/admission timestamp
and rational source phase. Developer checkpoints preserve these fields and
the legacy compatibility cursor when selected, alongside transport and DSP
state. See [CD_AUDIO.md](CD_AUDIO.md#guest-sample-latch).
See [AUDIO_OUTPUT.md](AUDIO_OUTPUT.md) for APIs, defaults and proof scope.

Execution returns `executed`, `miss`, `unsupported` or `budget`. `step`
tries generated code, records a miss, then optionally interprets the current
bytes. Unsupported instructions do not retire. Bus faults terminate the
run and are not resumable transactional exceptions. The headless runner
requires explicit step and tick budgets and writes no implicit saves or settings;
explicit BRAM export/session behavior is documented separately.

**Timing limit:** the current deadline prevents starting another instruction
once reached; the last instruction may cross it. Cycle totals are
instruction-level sandbox accounting, not bus-phase or IRQ accuracy.
CSL/CSH select low/high divisors 12/3. Their first two cycles use entry speed,
and the final cycle uses selected speed. Subsequent instructions consume the
live divisor, including generated code. `retire_speed` accounts for this
transition and increments exactly one instruction counter. Deadline checks
remain at instruction entry; a transition can cross the deadline completely.
The speed batch needed no extra divisor state. VDC memory-mapped accesses
add one CPU cycle at the live divisor; dedicated
ST0/ST1/ST2 take five cycles including their fixed port cost. Both execution
tiers synchronize device time, including waits and speed changes. Device
accesses sample instruction-entry time plus any preceding fixed waits; base
instruction cycles advance devices on retirement. This is an explicit
bus-phase approximation. Clocked VDC accesses now add queued VRAM stalls; dummy accesses and physical
penultimate-cycle IRQ sampling remain unqualified. See VDC.md, CPU_SEMANTICS.md,
CD_AUDIO.md and CD_CONTROL.md for event ordering
and reference differences. CD drive delays follow the selected Geargrafx
reference profile; settled handshake checks do not qualify CPU access phases
or physical drive latency.

## Media and boot boundary

CHD track padding, stored pregaps, virtual pregaps and disc time are separate
coordinates. Each CHD track is padded to four frames. MODE1 raw data starts
after its sync/address/mode header; the compressed hunk layout also includes
subcode space. libchdr performs decompression; this project does not implement
its own CHD codecs. Header SHA1 values are reported as claims, not verified
checksums. A requested file SHA256 hashes the actual compressed input.

BIN/CUE uses a separate bounded reader with explicit FILE-relative indices,
stored versus virtual pregaps, virtual postgaps and little-endian AUDIO payloads. Its compound
identity covers the exact CUE and all referenced files. Runtime reads and
Python extraction share that documented contract; consumer bindings pin every
component. See [MEDIA.md](MEDIA.md) for supported modes and explicit refusals.

The current boot path supports a single MODE1 data track (with other audio
tracks allowed), or a single-track 2048-byte ISO. It reads the IPL header in
the second data sector and treats boot-file sector fields as relative to
that data track for the supported path. This was verified on the local Ys
III input. Multi-data-track discs and other IPL coordinate variants require
an explicit profile and are not claimed supported.

The extractor rejects embedded zero-sector IPL programs, nonzero opening
modes, unsupported MPR offsets and programs crossing loader/BIOS regions.
It captures the supported initial payload, not a post-BIOS execution state.
The MPR7 System Card mapping is an explicit assumption; an optional supplied
ROM now permits bounded firmware execution. Initial BIOS work-RAM values and
BIOS initialization are not reconstructed. See [FIRMWARE.md](FIRMWARE.md).

## Planned hardware/runtime modules

| Module | Owns | Required proof before game claims |
|---|---|---|
| Scheduler / IRQ | Implemented aggregate boundary delivery, RTI, timer and priority; finer access phases remain | Independent Gear CPU/RAM/sequence-clock checks; timer-edge and MMIO phase qualification still needed |
| Video | Implemented VDC ports/raster, VCE palette, VRAM/SATB DMA, state inspection and continuous line-history output | Local historical pixel expectations and full-frame Geargrafx comparisons; physical fetch/contention and fine latch windows still needed |
| Sound | Implemented opt-in digital PSG synthesis, MSM5205 ADPCM decode, raw CHD CDDA, bounded 44.1 kHz stereo mixing and SDL/WAV output, alongside existing control/DMA state | Authored digital expectations; 56 raw CDDA stereo pairs and 24 PSG phase points match Gear; mixed/resampled/analog output and physical device qualification remain |
| CD | Implemented control, TOC, READ streaming, synthesized or opt-in captured-Q replies, original CHD RW_RAW data and optional calibrated distance seeks; subchannel byte FIFO/IRQ remains planned | Authored media/Q/state tests and separate original-core comparisons; bounded private CHD execution without captured subchannels is separate; no hardware qualification |
| Input | Implemented two/six-button pads, five-port TurboTap, guest-write-sampled reference profile and optional SDL slot-zero mapping | Independent protocol checks and synthetic host/virtual-device tests; physical-controller qualification still required |
| Persistence | Implemented opt-in 2 KiB CD BRAM export and isolated checked consumer sessions; migration and other persistent RAM remain planned | Authored save/reload, damaged/foreign files, concurrency and failure tests; per-title real save flows require separate qualification |
| Host | Implemented optional SDL3 window/audio playback, keyboard/gamepad mapping, nearest pixels, resize/fullscreen/pause and guest-clock pacing; opt-in TCP development control and bounded WAV capture; unthrottled device output muted; settings persistence remains | Synthetic renderer/input/audio queue and actual TCP tests; paced real SDL stream accepts/drains 930,219 frames; full audio-enabled route matches 25 retained guest images and original final guest state; no listening/analog parity claim |

System Card ROM loading, Standard/Super memory profiles and explicit
reset-vector firmware execution are implemented. Additional revisions,
electrical reset details and warm reset remain unqualified. The opt-in [System Card routine replacement](FIRMWARE_SERVICES.md)
documents flags, stack, timing, memory writes and error behavior per routine and
verifies each call against the real firmware; its first milestone still requires
the BIOS file. An experimental open
replacement project is listed in the research register; it is not bundled
or assumed to provide compatible firmware services.

## Enhancement and state contracts

Widescreen requires renderer visibility, world streaming, camera behavior,
HUD anchoring and scene exceptions. High-refresh output interpolates
presentation while preserving original simulation timing unless a separately
qualified game mod intentionally changes it. Neither is a compiler flag that
makes arbitrary games correct.

Implemented [consumer gameplay adapters](TITLE_ADAPTERS.md) provide guarded
retirement hooks, initial settings, transactions and an enhanced schema-2 HOST
checkpoint extension, with pristine/reference qualification. General future mod
packages still need dependency/conflict constraints and owned-resource/save
compatibility beyond this bounded contract. Co-op and
netplay require game-specific authority/state work; rollback also needs
deterministic simulation, captured inputs and complete device/CD state.

**Implemented developer checkpoint schema 1** uses runtime ABI 29 and is
restricted to exact reviewed builds. The host binds the executable, adjacent
DLLs, actual input identities, selected machine profiles and explicit reviewed
source/module context. It accepts paused TCP save and fresh-window restore
inside an existing startup-selected private directory. A load is refused after
fresh execution, started capture, new WAV output or a previous import; it is
not in-process rewind. BRAM export is excluded from imported runs.

The machine codec writes explicit little-endian fields, never native object
representations. It retains CPU/MPR/IRQ state, physical bytes/kinds/generations,
board/mapper state and optional Arcade Card, BRAM/protection, all video pending
access/DMA/raster/scroll/sprite state and completed/partial frames, full CD
handshake/FIFO/sense/seek/read state, TOC, source cursors and sample latches,
ADPCM RAM/ports/decoder/DMA/IRQ state, PSG phases/waveforms/held DACs and full
PCM queue/resampler/filter/legacy-cursor/cache state. Host recipe and remote
input masks/cursors are explicit fields. Read-only providers reconnect through
the fresh machine's checked configuration; foreign/stale source bindings refuse.
No guest clocks, reads, acknowledgements or queue drains occur during save/load.

Bounded length/schema/ABI/identity/digest checks and complete temporary-machine
validation precede commit. Exclusive new private files contain guest/firmware
bytes and cannot be public test fixtures. SDL handles/device queues, GPU
textures, sockets and wall-clock pacing are reconstructed, while guest PCM and
frame history remain exact. New output windows record imported pending audio
and source WAV provenance. Resumed receipts/captures distinguish imported
absolute clocks/counters from fresh suffix work. Complete checkpoint contracts
and current verification are documented in
[DEVELOPER_CHECKPOINTS.md](DEVELOPER_CHECKPOINTS.md).

Portable user saves, cross-build/module migration, emulator-state import,
rewind and rollback remain unimplemented. New device profiles need explicit
state coverage and continuation tests before they can be accepted.

ABI 21 additionally preserves the timer's stopped divider phase, separately
from its running deadline. The disabled reset phase affects timer reads;
see [TIMER.md](TIMER.md). Paused capture inspection is host-only read access
to the bounded accumulated retired-identity set, with loss/completeness and
per-tier counts. It does not create a guest snapshot or flush the capture.

ABI 22 additionally requires pending sense key/ASC/ASCQ/FRU and diagnostic
failure LBA/counters alongside the independent active SCSI response snapshot.
No snapshot format or automatic host-save persistence is introduced by ABI 22.
Later host-only explicit BRAM sessions retain ABI 22; they serialize only BRAM,
not CPU/device state, and are not save states.

ABI 23 additionally retains the VDC VRAM bus word, fetched sprite palette and
priority, and presentation-independent background scroll/mode tracking. CPU
prefetch, DMA and modeled rendering reads drive that shared word; undriven
addresses retain it. Continuous output consumes fetched sprite rows, while
snapshot/debug inspection stays pure. These are aggregate modeled events,
not electrical slot arbitration or queued CPU VRAM accesses. See [VRAM_BUS.md](VRAM_BUS.md).

ABI 24 additionally retains pending CPU VRAM read/write flags, shared transfer
countdown, three-master-tick carry, background access windows, HSync origin
and cumulative CPU VDC wait ticks. Clocked video defaults to queued accesses;
`--vdc-access immediate` preserves the prior aggregate reference path.
Developer checkpoints bind the selected profile and retain these fields.
ABI 24 itself did not introduce a snapshot format. See [VDC_ACCESS.md](VDC_ACCESS.md).

ABI 25 additionally retains the X/Y latch clocks, timely BYR low-write clock
and pre-latch BXR-write history used by live scroll updates. These remain
guest device state even with presentation disabled. The sector-provider
interface also adds a pure program-range lookup, distinguishing authoritative
gaps from unavailable metadata. Custom providers require rebuilding. The
later host-only developer checkpoint format preserves these fields without
an ABI change. See [VDC_SCROLL.md](VDC_SCROLL.md) and
[CD_POSITION.md](CD_POSITION.md).

ABI 26 changes generated guest-write semantics: PSG-bound writes consume
remaining instruction base clocks before the register update, including
per-byte block-transfer clocks. Device/IRQ sampling advances with those
clocks; interrupt delivery retains the retirement boundary. Low-level
supervisor writes remain immediate. This requires re-emission and a full
module/runtime rebuild even without a new serialized field. D9 end changes
also preserve the active CDDA sector before applying the terminal mode.
Checkpoint payload schema 1 remains exact-build-only. See
[AUDIO_BUS_TIMING.md](AUDIO_BUS_TIMING.md).

ABI 27 replaces the CD unknown-response flag with a typed policy and adds
a checked invalid-command counter. `nec-invalid` frames complete CDBs under
the NEC reference table before CHECK CONDITION and pending illegal-command
sense. Both fields are serialized, validated and configuration-bound; old
module binaries and checkpoints require fresh builds and states. The default
fault and legacy Gear response remain explicit. See [CD_UNKNOWN.md](CD_UNKNOWN.md)
for independent wire/reset differences and separate device/guest proof.

ABI 28 additionally serializes a validated CD drive timing enum after the
unknown-command policy. Configuration admission requires the same independently
selected timing profile. Package identity includes the timing option; paused
status reports it explicitly. The default fixed deadlines remain available,
but neither that default nor an offline ABI comparison permits cross-build
checkpoint loading. See [CD timing](CD_TIMING.md) and
[native migration contracts](NATIVE_MIGRATIONS.md#abi-28-migration-contract).

ABI 29 additionally serializes the selected subchannel profile, acquisition
metadata, counters and both CRC-validated Q latches. A different profile or
missing captured-media capability rejects restore atomically. The active
SCSI response includes partial `$DD` progress. This adds no cross-build
state compatibility; see [captured Q](CD_SUBCHANNEL.md).

## Validation and optimization order

The [VDC/ADPCM IRQ overlap matrix](VDC_ADPCM_IRQ.md) additionally checks IRQ1
priority over READ-fed ADPCM IRQ2 at a queued VRAM-access completion boundary,
guest status acknowledgement, RTI and pending-source handoff. Its direct
checkpoint cases retain supervised setup and actual interpreted work separately
from the autonomous original-core comparison.

The pure [VDC phase diagnostic](VDC_PHASES.md) independently predicts selected
blank queued-read waits from observed launch/entry clocks, DMA dots and queue
facts. Its explicit no-HSW profile does not drive simulation or alter runtime
clocks. Source/tier and HSW-exclusion evidence belong to the observing adapter;
off-profile horizontal-sync controls remain explicit refusals.

A separate periodic-HSW phase profile now models the selected line-start
horizontal-sync guard and even-slot parity together. Its adapter binds actual
latched lengths, live registers and Hstate/countdown snapshots independently;
the legacy no-HSW API still refuses HSW interference. The new profile handles
scanline wrap using pre-callback state and adds no runtime or checkpoint fields.

The [block/DMA IRQ matrix](BLOCK_DMA_IRQ.md) extends the autonomous fixture to
source assertion while I is already clear during all five block families.
Original N+2 continuation calls produce one completed instruction; checkpoints
stay at whole-instruction boundaries. The optional client
[wire journal and paused-status validator](PAUSED_OBSERVATIONS.md) retain raw
replies before admission and use explicit presentation policies. These add
contributor diagnostics and qualification without changing runtime semantics.
The pure [semantic frame-step helper](SEMANTIC_STEPS.md) separates running
poll cadence from actual paused endpoints. Its parsed seals retain transient
state rather than projecting it into equality; native tier conversion and
complete guest-state comparison remain explicit consumer contracts.
The separate [paused-write relation](PAUSED_WRITES.md) checks exact declared
RAM/counter/alias-generation effects while preserving fetched code and strict
comparison of other reported state. Its profiles and supplied code footprint
require independently bound host/consumer evidence. Closed wire journals can
also be archived losslessly to a new gzip file; streaming admission retains
the original exact decompressed bytes, IDs and forensic-prefix distinctions.

The [guest-driven DMA/IRQ checkpoint matrix](DMA_IRQ_CHECKPOINTS.md) joins
autonomous READ handshakes, ADPCM DMA and CPU IRQ2 entry/handler/RTI.
Synchronous interrupt entry completes within retirement; checkpoint boundaries
do not expose partially pushed frames. Original CPU calls and raw callback
clocks remain distinct from toolkit native/interpreted retirements and exact
same-tier checkpoint continuation.

The [coupled CD/ADPCM checkpoint matrix](CD_ADPCM_CHECKPOINTS.md) checks actual
READ data feeding DMA captures, pending RAM writes, ACK pulses and destination
restoration. Its direct-device and supervised guest-port paths retain separate
work counts. Original Gear's callback ordering differences remain raw evidence;
settled functional agreement is not a claim of identical event or bus timing.

The [CD READ checkpoint matrix](CD_READ_CHECKPOINTS.md) extends active-device
continuation beyond host-seeded state. Its authored direct-device checks cover
command/data/status phases, ACK deadlines and provider rebinding, separately
from host-supervised native/interpreted guest port operations and the original
register-driven Gear reference. Imported work and new suffix retirements stay
separate. It adds no portable checkpoint format or runtime-semantic change.

The host-only [state-aware route runner](STATE_ROUTES.md) adds finite data-only
assert/wait/pulse plans over one persistent TCP connection. It validates the
whole plan and preflights every status path/type and physical read before input.
Paused observations retain full before/after status and physical bytes;
quiescence compares all guest state, excluding only transport IDs and the exact
SDL audio presentation subtree `host.audio_output.host`. Type changes and new
fields outside that subtree remain compared. Accepted input masks are separate
from guest-write latch sampling, and video-frame duration does not count guest
controller polls. Scoped cleanup and route/frame/wall bounds stop failures.
This contributor interface changes neither runtime ABI 26 nor guest semantics.

The code-free [audio trace contract](AUDIO_TRACES.md) validates fixture/engine
identity and explicit source, HPF, mixing or resampling domains. Its comparer
refuses incompatible domains and reports the first unequal sample without
normalization. Independent guest pipeline probes retain actual pre-filter
and post-filter observations separately. This contributor capability changes
neither runtime ABI 26 nor guest synthesis or output defaults.

1. Independently expected synthetic CPU/media facts.
2. Native/interpreter state and memory comparisons.
3. Independently developed emulator CPU/bus/device traces.
4. Frame/audio/input comparisons for bounded deterministic routes.
5. Real gameplay, save/load, repeated scene transitions and campaign routes.
6. Matched performance measurements, then safe block fusion and caching.

The first two levels exist in the baseline. An optional Geargrafx MCP adapter
also compares single-step registers and work RAM against an independent
emulator. A bounded speed adapter compares CPU-entry timestamp deltas and
explicitly reports Geargrafx's different transition rule; device traces and
full cycle parity remain open. The current dispatch favors auditability
and mutation safety; it is not an optimized endpoint or a speedup claim.

## Optional software bus observation

[Bus tracing](BUS_TRACES.md) uses a bounded thread-local host attachment, with
no observer fields in CPU/Bus or serialized machine state. Supported `pce::step`
calls bracket actual execution; callbacks record successful data method returns.
Instruction fetches use a separate suppressed path, preserving original guest
behavior while excluding fetches that translated scalar operations do not make.
A regenerated module capability gates host tracing without changing ABI 29.
Native span must be 1; traces retain entry source identity, actual access-time
mapping, raw clocks, retirement deltas and their own final boundary.
Checkpoint provenance is frozen at first attach. The observer auto-detaches at
its finite bound; checkpoint reload after attach refuses. The launcher checks
producer/recipe/origin/limits and the host's closed trace hash.

## Immutable ROM data facts

The opt-in [ROM data derivation](ROM_DATA.md) extends bounded static discovery,
not guest execution. It reads only explicitly permitted driven immutable ROM
under the full bound image/mapper/MPR context. Pointer bytes and terminal values
have independent ordered witnesses; conservative joins retract conflicting facts.
Unknown reads do not imply an unresolved edge until control flow needs the fact.
The new policy composes existing calls/vectors/tables and carries the exact
rederived three-file graph through consumer preparation. Translated loads continue
to access live memory and ordinary source guards. Runtime/emitter/ABI 29 and
checkpoint serialization are unchanged; fresh exact-build state remains required.

## Conservative register evaluation

The opt-in [register evaluator](REGISTER_EVAL.md) extends discovery facts to
A/X/Y/C/D/T, with unknown seed status, component-wise joins and stale-path
retraction. Permitted ROM operand reads reuse the independent per-byte source
resolver. Integer/valid-BCD operations infer candidate facts only; untracked
transfer memory, restored status and invalid inputs remain unknown. Exact graph
rederivation binds every result through consumer preparation. Generated operations,
runtime C++/emitter, ABI 29 and checkpoint encoding are unchanged; new exact-build
contexts still require fresh checkpoints. Branches are not pruned by status facts.

## Conditional candidate analysis

The opt-in [branch policy](BRANCH_FACTS.md) extends register facts with N/Z/V,
prunes only known conditional arms and refines the tested bit on unknown flag
edges. Source-qualified immutable bit operands can decide BBR/BBS; writable/test/
restored effects remain conservative. Joins broaden stale decisions and retract
invalid dependent paths. Explicit seeds and source/count bounds remain intact.
Every predicate/edge is rederived through consumer preparation. Runtime branches,
emitter/ABI 29 and checkpoint encoding remain unchanged; source/package/build
contexts still require fresh exact-build states. This is not interrupt closure.

## Relative saved stack analysis

The explicit [stack policy](STACK_VALUES.md) extends ALU/branch/call derivation
with I and bottom-first masked saved bytes. Scalar joins lose conflicts; saved
bits retain only common known values at the same source/calling/depth state.
PHA/PHX/PHY, partial PHP, corresponding pops, encoded JSR/BSR words and balanced
RTS preserve facts for subsequent mapping/index/condition decisions. MPR1 must
identify canonical WRAM; aliases preserve cells, unsafe writes/mapping/SP changes
and underflow/capacity stop. No initial SP/RAM or interrupt frame is invented.
Canonical rederivation and consumer closure own the complete evidence. Runtime
memory operations, source guards, emitter and ABI 29 remain unchanged. This is
candidate recovery, not runtime constant folding or routine/interrupt closure.

## Bounded writable-data analysis

The explicit [WRAM policy](WRAM_VALUES.md) adds up to 256 permitted canonical
full-byte facts to source/calling/depth states. Initial cells are unknown; joins
retain only equal values. Source-authorized reads, scalar writes/RMW/tests and
T-mode arithmetic can recover data and pointer facts. Unknown writes invalidate,
stack-page tracking is excluded, and mutable vectors are reevaluated per state.
Both pointer bytes need provenance and each target needs existing ROM fetch
admission. Known-safe indirect stores preserve protected frames; mapper and
interrupt hazards remain explicit. Three-file rederivation and consumer closure
own all value/effect/read evidence. Generated memory operations and source guards
stay dynamic; no runtime C++/emitter, ABI 29 or checkpoint-format change.

## Ordered memory-flow analysis

The optional [memory-flow policy](MEMORY_FLOW.md) preflights block length,
relative temporary stack capacity/mapping, every stack alias and the full SF2
mapper-write span before sequential copy inference. Permitted reads see prior
writes, including WRAM aliases; unknown reads lose only affected byte values.
Safe scalar write addresses refine mapper barriers. Explicitly enabled mutable
tables enumerate every X byte from current per-state facts, retain separate
permissions and blocked witnesses, and refine X per resolved edge. Joins rederive
and retract stale edges. No PC-only mutable pointer cache, assumed initial RAM,
absolute-SP/device/interrupt closure or runtime value specialization is added.
All witnesses survive canonical graph/consumer rederivation. Runtime C++, emitter,
ABI 29 and checkpoint serialization stay unchanged; exact new builds need new states.

The separately versioned startup-stack-clear opt-in permits stack-overlapping
block destinations only with no tracked call/IRQ frames, zero relative depth
and no saved cells. It discards all restored A/X/Y facts rather than assuming
temporary register saves survived. Other status facts remain intact except T.
Stack source bytes remain unknown/unpermitted; live frames retain the original
barrier. This makes unframed startup clears traversable without assuming an
initial SP, caller or zeroed memory. Legacy policy graphs keep their exact
original derivation and do not silently acquire this behavior.

## Proven cartridge selector transitions

The optional [mapper policy](MAPPER_FLOW.md) requires the explicit SF2 profile
and memory-flow prerequisites. A proven scalar write destination selects the
latch from its low address bits, independent of stored data. An ordered block
read uses the current selector before its destination write updates the next
window. Entry instruction/operands remain decoded once. Every intermediate
selector/source witness and final control successor is canonically rederived;
the key still includes full selector/MPR/calling state. Joins retract uncertain
indexed continuations. Unsafe stack spans, unknown addresses and all analysis
bounds remain frontiers. Four-bit latch and effective-window transitions are
counted separately. Generated operations retain live memory and source guards;
runtime C++, emitter, ABI 29 and checkpoint encoding remain unchanged.
