# Upstream reference review — 27 November 2026

References inform independent implementations and explicit tests. Repository
updates do not automatically replace the pins or meanings of historical proof.
No upstream runtime implementation or title-specific patches are vendored here.

## RondoRecomp

The reviewed tree [a4f2545](https://github.com/gminustwo/RondoRecomp/tree/a4f254542e3e85244c229e3e12643f85ee9e162b)
is 49 commits beyond our earlier credited `c94048b` reference. Its expanded
renderer exposes sprite masks, underlays, row palettes and wider scene handling.
These useful interfaces informed our [immutable port helpers](PORT_RENDER_LAYERS.md).
Ports still own scene recovery, room limits, actor spawning, HUD and gameplay.
The new example extrapolates its authored pattern, not unknown game data.

The upstream [blanking correction](https://github.com/gminustwo/RondoRecomp/commit/2b17d6f1fe44d7c01abe81df4dfbcd873f1a5e36)
led to an independent phase-specific check. We corrected only frame-latched burst;
current CR bits alone do not identify it. [Evidence and differences](BURST_COLOR.md)
keep sprite-only and mid-frame behavior separate. Rondo's title patches, artwork,
pause menu, BIOS replacements and extra-CPU slowdown mode are not shared defaults.

## Geargrafx

Initially reviewed HEAD [5f3817c](https://github.com/drhelius/Geargrafx/tree/5f3817cc2041edf066a22b21384f7c8aba9bbbc3)
is [38 commits beyond the fixed `d3e264c` oracle](https://github.com/drhelius/Geargrafx/compare/d3e264c937be5ddaf67722899ec67293303f96c6...5f3817cc2041edf066a22b21384f7c8aba9bbbc3).
Latest release at review was 1.8.9. The current source review and executions of
our older pinned oracle remain distinct evidence.

| Update | Toolkit assessment |
| --- | --- |
| [VCE B&W support](https://github.com/drhelius/Geargrafx/commit/20c48a2b043478d4e715c5b7bfb73c8d1b112f28) and [shader flag fix](https://github.com/drhelius/Geargrafx/commit/435755f1c9d6de54a2f39199485d671aa8b27288) | Useful additional reference. Gear rounds luminance and uses horizontal-sync latching; our declared Mesen digital profile truncates and samples per dot. That difference needs its own qualification, not an undocumented replacement. |
| [Video timing uniforms](https://github.com/drhelius/Geargrafx/commit/937ea1eaf47859b36273713d21d289801acc24bd) and [frame-aware shader history](https://github.com/drhelius/Geargrafx/commit/c948242486abdafce05f9a778145adfbcfb6ff90) | Useful future temporal/composite shader inputs. Our current presets are stateless. The layer example uses guest sequence and checkpoint epochs, so paused redraw/resize does not advance its effect. No new temporal GPU shader is claimed. |
| [Clock-based pacing](https://github.com/drhelius/Geargrafx/commit/134d8b424443352b839829120e374aee38a7618c) | Our host already uses guest-clock pacing and late rebasing. Preserve separation from guest simulation and avoid unqualified catch-up/audio bursts. |
| [CUE backslash paths](https://github.com/drhelius/Geargrafx/commit/f7237015e04e5a980e958d2a772a231fbc611207) | Already implemented and tested here. |

The changed core files did not identify another new HuC6280, CD transport or PSG
correction to adopt in this review. Gear's current burst output still differs
from Beetle/Mesen; that is documented rather than hidden behind a parity claim.
Hardware, broader title routes and per-dot analog behavior remain separate gates.

A follow-up source check during this batch found one newer commit,
[a8c3a7d — Start Paused and MCP control](https://github.com/drhelius/Geargrafx/commit/a8c3a7d5ba840427349860b4bf3bd0d5671808c5).
Its changes are in the desktop/debugger/MCP layer, not the CPU/VDC/audio core.
New `load_media` and `debug_reset` schemas accept `stop_at_start: true`, and the
response reports `paused`. Reference workflows using that version should request
the explicit stop and verify it, rather than assuming a load/reset pauses before
the first instruction. Older pinned servers do not necessarily accept that
argument: inspect their schema before sending it. The toolkit's own equivalent
is already `--dev-start-paused on`. This is source/schema review only; the new
Gear binary was not executed or substituted for historical reference pins.

## Geargrafx 1.8.10 oracle (30 November 2026)

1.8.10 is now the current MCP oracle at `.deps/geargrafx-oracle/` (executable
`017b53f6…`). [Qualification](REFERENCE.md#reproduce): every documented
executable suite and shard reports the same result as on the 1.8.4 baseline.
The baseline is retained at `.deps/geargrafx-1.8.4-oracle/` for proofs bound to
its digest, and so is the Nov 13 `d3e264c` build used by
[burst colour](BURST_COLOR.md).

Two things had to be true first:
- The shared MCP client now requests `stop_at_start` where offered (#137).
  Otherwise every 1.8.10 reference would start after an arbitrary stretch of
  running.
- Each suite runs in its own output folder. Suites that share a synthetic CD
  input refuse to overwrite one another's.

Source-compiled probes keep their own Geargrafx source pins; this update does
not change them. The 1.8.10 core changes reviewed above are:
- VCE field-latched frame length;
- dot-clock row alignment;
- composite black-and-white luma.

None of them changed a documented suite. The frame-length timing differs from
Mesen, and the toolkit keeps its explicit refusal for that case.

## Completed-frame presentation follow-up

The initial fresh review found both heads unchanged at the pins above; the
later Gear debugger-only follow-up is recorded separately. The next useful
transfer is Gear's new-frame-only history policy: our
[completed-frame timing and effects](PRESENTATION_EFFECTS.md) distinguish the
current CPU clock from the timestamp of the displayed guest image. Softness and
bounded bright-value persistence have a deterministic software path; screenshots
and paused redraws do not supply extra effect frames. Existing GPU binaries and
the Mesen digital grayscale profile remain unchanged.

Rondo's shared layer/mask/underlay and tilemap interfaces are already included.
Its game-specific wider world, camera rules and assets remain consumer work.
Audited Python renderer-source graphs are still a separate gap: the supported
renderer source integration remains CMake `PORT_RENDERER`.
