# Coverage atlas and input explorer

This example uses an authored program, without a game, BIOS, desktop window or
GPU. It qualifies the supported headless TCP/checkpoint path, then exports a
source-bound atlas and an offline dark viewer from an actual fresh capture.

From the toolkit root, with the audited Windows LLVM-MinGW bundle described in
[build recovery](../../docs/BUILD_RECOVERY.md):

```powershell
python examples/coverage-explorer/workflow.py --toolchain-root PATH_TO_BUNDLE --out .local/coverage-explorer-proof
```

The output must be new. The workflow builds one recoverable consumer, runs one
frame to create its own reference-capable seed, and forks two ordinary 12-frame
input choices in independent native processes. It resumes the completed frontier
without running another guest, and runs a separate interpreter-reference fork
from the same original seed. The canonical typed checkpoint inspector compares
the full HOST/CORE state while projecting only four execution-tier counters.
Raw captures must be complete and agree with fresh instruction counts; imported
checkpoint work remains separate. No game code, PC, RAM or interrupt is forced.

Typed inspections use an owned temporary directory outside the SDK, as required
by their output-protection contract. Every original diagnostic file is checked
against `typed-evidence.zip` before that temporary directory is retired; the
archive preserves original paths as historical evidence rather than rebinding
them as live reports.

`coverage.json` retains the capture's full PC/MPR/byte identities and original
provenance. `coverage.png` transports the exact atlas plus explicit lossy legacy
map channels. `coverage.html` is self-contained: open it locally in a browser.
The byte links use a caller-declared linear projection known for this authored
fixture, not a general mapper or disc model. `advice.json` lists unclassified
source spans without declaring them executable.

Keep all generated output private. Atlas/viewer files can contain instruction
bytes and checkpoint provenance even though the full source image is not
embedded. This is bounded authored qualification, not a retail campaign,
physical audio/GPU test, cross-build migration or whole-game coverage claim.

For your own inputs, see [coverage interchange and viewer](../../docs/COVERAGE_ATLAS.md)
and [input exploration](../../docs/INPUT_EXPLORATION.md). The PNG container bridge
does not establish that a foreign recompiler understands PCE mapping contexts;
classification hints and verified native execution remain separate.
