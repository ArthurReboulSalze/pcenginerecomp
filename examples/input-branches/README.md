# Input-driven RAM discovery

This authored 8 KiB HuCard samples the ordinary two-button joypad once per guest
VBlank. Neutral and I enter distinct ROM routines, shift an input-history byte,
update literal counters and execute a guest-written RAM routine. Its immediate
operand switches between `$11` and `$22` at the same logical PC and MPR mapping.
The ROM template is data; the baseline declares ROM instructions only.

Run from a source-stable SDK with the supported LLVM-MinGW bundle:

```sh
python examples/input-branches/workflow.py --out .local/input-branches --toolchain-root PATH_TO_LLVM_MINGW
```

The output must be new. This command builds two headless recoverable consumers;
it uses dummy video/audio drivers and opens no desktop window.

The workflow:

1. Boots the authored HuCard in a source consumer, advancing complete reference
   frames until eight actual neutral samples assert its ready flag (at most 16
   frames). Phase/history/markers and both hit counters must match literal values.
2. Explores six one-frame reference forks through depth two: `0`, `1`, `00`,
   `01`, `10`, `11`. Actual raw captures must include both RAM instruction variants.
3. Uses supported feedback with history version 3 to prepare a separate native
   consumer. It boots that consumer independently and creates its own seed;
   checkpoints never cross between the two builds.
4. Runs the same six native forks. Each must have zero interpreted instructions
   and zero guard misses, match the literal input-history rules, and agree with
   an independently launched reference fork from that exact native parent seed.
   Canonical typed whole HOST/CORE comparison permits only four tier counters.
5. Rechecks completed resume with no new claims, and exports the source discovery
   history as advisory atlas JSON/PNG/HTML. RAM source variants remain explicitly
   unmapped to ROM offsets. These classifications are not native qualification.

The controller's optional `memory_ranges` reads bounded, nonoverlapping physical
ranges while paused, checks unchanged guest status and hash-binds `memory.json`
alongside the original TCP evidence. It changes no guest memory or CPU state.

Raw captures, checkpoints, journals, source/build bindings and failed attempts
remain private in the selected output. Typed diagnostic outputs are created
outside the SDK, byte-verified into a ZIP with a manifest, then their temporary
originals retire. Archived paths are evidence locations, not live admissions.

This is bounded authored input/overlay testing. It establishes no retail-game,
whole-game, campaign, hardware, speaker-audio or checkpoint-migration result.
The interpreter warmup is imported work; only each fresh fork's own counters
describe the work performed in that fork. `receipt.json` reports actual outcomes;
the existence of this example alone does not mean a qualification has passed.
