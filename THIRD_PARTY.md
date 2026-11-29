# Sources and dependency terms

The original compiler/runtime code is MIT licensed. No SNESRecomp,
PSXRecomp, Mesen, Mednafen, HuC, or N64Recomp implementation is vendored or
linked into the baseline runtime. Architecture research does not change the
licenses of those projects.

The opcode/mode matrix in `pcerecomp/isa.py` follows the instruction facts and
layout of MAME's `src/devices/cpu/h6280/6280dasm.cpp`, checked at commit
`da9333a2a5123012a939e78c3f2df7175ea7d100`. Its attribution and BSD terms are
retained in [licenses/MAME-HuC6280.txt](licenses/MAME-HuC6280.txt).
Execution bodies were written for this project; the MAME CPU implementation
is not included.

CHD decompression is optional and uses a separately acquired **libchdr** at
`47d794151b2b64f6aba60304e6480f4f5a2bc24b` (BSD-3-Clause). Its bundled LZMA,
miniz, zstd and dr_flac dependencies keep their own notices. The source and
binary stay in ignored `.deps/` when the opt-in bootstrap script is used.
Any future binary distribution including this dependency must carry its
actual dependency notices. The baseline source repository ships no libchdr
binary or source archive.

The optional desktop host links a separately supplied **SDL3** SDK (zlib
license). The tested Windows x64 SDK is 3.4.18; default headless builds do
not require SDL. SDL source and binary archives remain in ignored `.deps/`.
The upstream license is retained in [licenses/SDL3.txt](licenses/SDL3.txt).
A binary distribution including SDL3 must preserve that notice and any
applicable dependency notices. No SDL binary is published in this repository.

Windows consumer packaging also collects the selected toolchain's linked
non-system runtime DLLs. For example, the tested LLVM/MinGW toolchain requires
libc++ and libunwind. These remain third-party binaries under their actual
upstream terms; a distributor must carry the applicable runtime notices.
The package builder does not fetch libraries or grant redistribution rights,
and this source repository contains no compiler-runtime DLLs. Dynamic modules
explicitly supplied as media dependencies are separate from linked imports.

The optional independent-reference harness controls a separately supplied
Geargrafx executable (GPL-3.0) through its MCP interface. The emulator is not
linked into this runtime or redistributed in this source repository. Use a
dedicated portable instance under `.deps/`; its own license remains in force.

Geargrafx's [new-frame-only rendering history](https://github.com/drhelius/Geargrafx/commit/c948242486abdafce05f9a778145adfbcfb6ff90)
also informed the completed-frame presentation contract. The bounded software
effects here are original implementations; no upstream renderer code is linked
or copied into the toolkit.

The optional [HuC6280 vector adapter](docs/HUC6280_VECTORS.md) reads the
**SingleStepTests/huc6280** test corpus (MIT, Copyright (c) 2025 SingleStepTests)
at commit `4ce378e04e243437e6f74dfe76c3cb7c70e45bf1`. The vectors were generated with
Mesen (GPL-3.0); they are numeric test data only, fetched on demand into an ignored
folder and verified against `tests/huc6280_vectors.sha256`. No Mesen code, table or
binary is vendored, linked or executed. The notice is retained in
[licenses/SingleStepTests-huc6280.txt](licenses/SingleStepTests-huc6280.txt).

SNESRecomp and PSXRecomp currently use PolyForm Noncommercial 1.0.0.
N64Recomp uses MIT; N64ModernRuntime and Mesen use GPL terms. They are
research references, not an interchangeable pool of MIT code. See the
revision-linked [research register](docs/RESEARCH.md).

Disc images, System Card firmware, generated game translations, extracted
assets, traces containing code, and owner save data are not part of this
repository or covered by its license. No game compatibility or distribution
rights are implied by a successful build.

## Software bus observation adapters

The authored `scripts/bus_event_reference.py` runner builds the existing pinned
Geargrafx and Beetle original cores in separate GPL reference executables. Private
source snapshots retain their upstream licenses and original memory/CPU bodies;
read-only instrumentation observes both direct and handler paths. GPL reference
code is not linked into the MIT runtime. See [bus tracing](docs/BUS_TRACES.md)
for exact source pins, callback limits and independent evidence scope.

## RondoRecomp research and architectural credit

[RondoRecomp](https://github.com/gminustwo/RondoRecomp/tree/c94048bc790f7b4680365721a84da9d567b68280)
by gminustwo informed original implementations of loader sweeps, changing-operand
handling, discovery feedback, player-side setup and compressed guest rewind.
The later [rendering interfaces](https://github.com/gminustwo/RondoRecomp/tree/a4f254542e3e85244c229e3e12643f85ee9e162b)
also informed independently written immutable layer/mask/underlay and tilemap
helpers. Title-specific patches, effects/assets and upstream runtime code are
not included. Blanking behavior is separately checked against other references.
The author granted permission to adapt tools/code for this project; the owner's
original exchange is retained privately. See the
[attribution notice](licenses/RondoRecomp-notice.txt). No upstream implementation,
game data or generated game source is vendored. This permission does not relicense
the whole upstream repository or its third-party dependencies.

Optional supplied compiler bundles retain their original files/notices and
executable permissions. The exporter verifies bytes and requires notices; it
does not determine all redistribution obligations or supply a compiler license.
No compiler bundle is checked into this source repository.

## deepeel and m0boy discovery research

r043v's [deepeel](https://github.com/r043v/deepeel/tree/a9050514293c2e82f5f89faf8fc9d61745f1fdce)
and [m0boy](https://github.com/r043v/m0boy/tree/1725a80847851dfa08584a48af3240b1ae5f5067)
informed source coverage atlases, evidence visualization, residual suggestions
and resumable input exploration. Both repositories publish MIT notices. The
toolkit implementation is authored here; no foreign emulator, runtime state,
game media or generated game program is vendored. PNG metadata interpretation
references deepeel's `src/report/map.c` and coverage declarations. An isolated
private test compiles the unchanged pinned m0boy PNG reader against an existing
miniz compatibility dependency; that reference reader is not linked into or
distributed with the toolkit. See [coverage interchange](docs/COVERAGE_ATLAS.md)
and [input exploration](docs/INPUT_EXPLORATION.md) for the adopted mechanisms,
validation scope and preserved evidence boundaries.

r043v also shared the periodic-checkpoint/TAS-input/random-branch exploration
method behind [checkpoint replay](docs/CHECKPOINT_REPLAY.md). Its controller and
generator are authored here. The input-only BK2 adapter follows primary
[BizHawk format and controller source](https://github.com/TASEmulators/BizHawk/tree/70449050af581f42e4b8d289dc431f3ac19cc6bc/src/BizHawk.Client.Common/movie),
including the historical possibility of MD5 in `Header.SHA1`. No BizHawk code,
core, savestate, commercial ROM or third-party movie is distributed with it.

A further source recheck of
[deepeel 31528c68](https://github.com/r043v/deepeel/tree/31528c68dacd4fb5e4fd429a10156f56b2dc8e3b)
and [m0boy 44c5f890](https://github.com/r043v/m0boy/tree/44c5f89012b963b570e81d149caa7e3397979605)
informs [recorder compatibility and state comparison](docs/TAS_SYNCHRONIZATION.md):
named per-frame memory blocks, a preceding-frame mismatch history, explicit
recording-core settings and instruction/I/O divergence diagnostics. Their
calibration constants and permissive diagnostic comparisons are not adopted as
hardware truths or qualification rules.
