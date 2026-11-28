# Reproduce an additive native extension

The authored program loops through two counters, reaches a late instruction and
writes a marker. The source module declares every instruction except that late
entry. The destination adds exactly that guarded identity. Declarations contain
no execution hits. No ROM, firmware, debugger edits or GPU are used.

On Windows with the supported LLVM-MinGW/Ninja bundle:

```powershell
python examples/checkpoint-continuation/workflow.py --toolchain-root PATH_TO_BUNDLE --out .local/continuation-example
```

The default uses two compiled-cache-MISS producers. Select the actual recoverable
producer for either package without changing or flattening its sealed receipt:

```powershell
python examples/checkpoint-continuation/workflow.py --toolchain-root PATH_TO_BUNDLE --source-producer recovery --destination-producer recovery --out .local/continuation-recovery
python examples/checkpoint-continuation/workflow.py --toolchain-root PATH_TO_BUNDLE --destination-producer recovery --out .local/continuation-cache-recovery
```

Each invocation needs a new output directory and compiles both packages afresh.
The report records the producer choices and original receipt digests, and checks
that SDK, workflow and producer receipts stay unchanged through qualification.
Recovery selection tests completed recoverable builds; it does not deliberately
interrupt a compiler or migrate checkpoints from an older SDK.

The new output directory contains two audited compiled packages, an unchanged
source checkpoint, the reviewed admission and fresh source/native/repeat/
reference suffixes. Native repeats must match complete checkpoint bytes. All
four suffixes compare complete encoded HOST/CORE, full RAM, guest RGB, digital
PCM and per-identity retirements. Only four execution-tier counters and the
source package's one expected guard miss are projected.

The original prefix remains imported work. This is a bounded authored example,
not retail compatibility or whole-game coverage. The initial proof used a
25,579-native/zero-interpreter prefix and 12-frame suffixes: the source retired
329,342 native plus one interpreter instruction, while each destination native
suffix retired 329,343 native with zero fallback. Pending 39 PCM frames and the
759-frame source WAV cursor survived import. The reference suffix retired the
same 329,343 operations through the interpreter.

See [supported continuation contracts](../../docs/CHECKPOINT_CONTINUATIONS.md).

## Exercise more than 256 retained originals

```powershell
python examples/checkpoint-continuation/workflow.py --toolchain-root PATH_TO_BUNDLE --history-inputs 257 --out .local/continuation-history-v3
```

`--history-inputs N` accepts 257 through 4095; omitted/zero keeps the original
declared fixture. The source package retains N authored capture-format model
originals in history schema 3; the destination retains N+1 after adding its late
identity. Distinct producer-capacity fields give the model originals distinct
byte identities. Their counts are synthetic input data, explicitly marked
`input_execution_evidence=false`, and are separate from measured TCP work.

The workflow checks exact original bytes and selection-stage inheritance through
preparation, producer builds, continuation admission and native/reference
checkpoint suffixes. Running the command is required to establish its results;
the presence of a model history alone establishes no guest execution. Each run
needs new output and the exact same SDK/media/package bindings as the ordinary
example. History v3 changes transport limits, not checkpoint encoding or ABI.

## Measure operation-local lowering reuse

Add `--benchmark-lowering` to an invocation above to record real emitter and
raw-check metrics without changing its guest route:

```powershell
python examples/checkpoint-continuation/workflow.py --toolchain-root PATH_TO_BUNDLE --source-producer recovery --destination-producer recovery --benchmark-lowering --out .local/continuation-lowering
```

The controlled comparison uses the original complete fresh lowering gate versus
the normal scoped gate. Both sides share parsed-project validation within a
fresh operation-local epoch. AB/BA order repeats the comparison; every request
still calls `project.verify`, original emitter functions are counted rather than
replaced, proofs must match, and original input hashes must remain unchanged.
Each baseline phase performs four real emissions; each scoped phase performs two
and reuses the two proven results. A standalone diagnostic is reported separately,
since it also lacks parsed-project reuse and is not a clean measure of this change.

The report also counts actual lowering during continuation admission and launch
preparation. Admission proves each producer once across its internal repeated
checks. Each subsequent destination launch still freshly proves both producers.
These scopes close before normal guest execution: no cached launch argv or
capability is carried through a running native/reference suffix.

A larger offline fixture needs no compiler or game:

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
python scripts/benchmark_lowering.py --out .local/lowering-8192.json
```

It creates 8,192 source and 16,384 destination **declared** NOP identities, emits
real modules, and repeats the same controlled comparison. It records no guest
retirements or capture hits. New authored graphs and re-emission scratch use
owned temporary directories and are removed before the compact report is saved.
`--source-identities 1024` selects a smaller smoke fixture. To test a larger
identity catalogue without increasing the authored code image:

```powershell
python scripts/benchmark_lowering.py --source-identities 32768 --out .local/lowering-32768.json
```

That option declares 32,768 source and 65,536 destination identities over the
same 16 KiB NOP image. Fetch slots 2/3 remain mapped to banks `$80/$81`; only
unused MPR slot 6 varies across two source and four destination contexts.
Logical PCs and source offsets repeat within that image, while every complete
PC/MPR/source identity is distinct. These are authenticated static byte
witnesses, not additional code bytes or executed paths.

Snapshot and history counters separately cover their actual readers and content
revalidations, not all filesystem I/O. History revalidation can delegate to snapshot
validation, so the channels may overlap. The wrappers always run the original
functions; timing includes their overhead. Results apply to the exact authored
graphs and options, not general build-time or gameplay throughput guarantees.
