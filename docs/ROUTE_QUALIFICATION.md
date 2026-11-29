# Qualifying a route natively

`python -m pcerecomp qualify-route PLAN.json OUT` takes one input route, such as
a TAS input script, from an interpreter run to a fully native run, then checks
the two against each other. It replaces hand-written per-game drivers. It is the
procedure used for the Ninja Spirit TAS in [TAS synchronization](TAS_SYNCHRONIZATION.md).

## Plan

```json
{
  "format": "pce-route-qualification-plan-1",
  "schema": 1,
  "recipe": "recipe.toml",
  "boundaries": [1700, 2300, 21400, 22000, 31700, 31776, 32376],
  "endpoints": [31776, 32376],
  "forks": [{"seed": 21400, "frames": 600}],
  "build": {"generator": "Ninja", "toolchain_root": null, "cmake_args": []}
}
```

- `recipe` is a [preparation recipe](PREPARE_PROJECT.md) with `runtime.tier =
  "hybrid"` (reference and native in one package) and a bound `input_script`.
  Paths are relative to the plan file.
- `boundaries` are the frames (1..64, sorted) where every run saves a
  checkpoint and where native and reference host status are compared. The
  last one is where the route ends.
- `endpoints` (default: the last boundary) are boundaries where full WRAM and
  the guest RGB image are also captured and compared byte for byte.
- `forks` (up to 8) restore the native checkpoint at a boundary and run a
  further `frames` natively, again natively, and on the interpreter.
- Optional `step_frames` (1..600, default 600), `capture_limit` (default
  1,048,576) and `build` options for [recoverable builds](BUILD_RECOVERY.md).

## Phases

Run all three with `--phase all` (the default), or one at a time. Each phase
writes `OUT/<phase>/receipt.json` and refuses to start unless the previous
phase passed with the same plan and the same SDK source identity. Outputs are
never overwritten: a failed phase keeps its receipt, and a retry needs a new
output directory.

1. **baseline** prepares and builds the recipe, then runs the route on the
   interpreter reference with an extended capture.
2. **native-build** feeds that capture into a fresh consumer
   ([feedback](NATIVE_GAPS.md)) and builds it.
3. **qualify** runs the route natively and requires:
   - zero interpreted instructions and zero guard misses, and a natural quit;
   - the same source-hit ledger as the reference (every executed identity,
     with the same hit count);
   - every host status field equal at every boundary except `execution_policy`,
     `native_steps` and `interpreter_steps`;
   - byte-identical WRAM and guest RGB at every endpoint;
   - for each fork: byte-identical native and repeat checkpoints, equal
     native/repeat/interpreter ledgers, and an equal typed HOST/CORE comparison
     with only the four tier counters projected.

Typed checkpoint inspection refuses output inside the SDK tree, so the command
inspects in a temporary directory and copies the reports into `OUT`.

Do not edit SDK source while a phase runs: consumer builds verify the exact
source digest, and the phase also re-checks it at the end.

## What it does not prove

This qualifies one named route in this build. It does not establish whole-game
coverage, synchronization with the emulator a movie was recorded on, or hardware
accuracy. Agreement between the native and interpreter paths of this runtime is
internal evidence; compare against an independent core for those claims.
