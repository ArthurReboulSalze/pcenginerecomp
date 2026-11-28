# Source coverage atlases

A coverage atlas is a private, source-bound inspection document. It joins byte
classifications, reported evidence and complete instruction identities without
turning a map into compiler permission. Every document is explicitly
`advisory=true` and `execution_evidence=false`. It is not a native coverage
certificate, capture replacement, save or automatic code-discovery input.

## Export, import and inspect

```sh
python -m pcerecomp coverage-export .local/source.pce --capture .local/capture.json --out .local/atlas.json
python -m pcerecomp coverage-export .local/source.pce --history .local/history/history.json --format png --out .local/atlas.png
python -m pcerecomp coverage-import .local/atlas.png --image .local/source.pce --out .local/imported-atlas.json
python -m pcerecomp coverage-view .local/imported-atlas.json --image .local/source.pce --out .local/atlas.html
```

Create parent directories first; outputs must be new. Capture and history inputs
are mutually exclusive. Omitting both produces a source-bound atlas with no
invented instruction observations. Source and observation inputs are rechecked
at output boundaries. No command starts a game or changes source media.

For deepeel import, use the original exported PNG. A screenshot or an image
re-encoded by a chat service may have lost its embedded coverage metadata.

The source binding is SHA256, exact byte size, `raw-file-byte-offset` coordinates
and `normalization="none"`. A copier header, bit reversal, compressed container,
bank mapper or disc sector mapping is not silently normalized. For a CHD, raw
file offsets describe that CHD file, not cooked sectors or guest RAM addresses.

### Guest addresses are not file offsets

Admitted HuCard declarations and static discovery now provide their own mapping:

```sh
python -m pcerecomp coverage-export .local/game.pce --declarations .local/roots.json --out .local/static.json
python -m pcerecomp coverage-export .local/game.pce --discovery .local/discovery --out .local/discovered.json
```

These use the official source loader, including explicit board selection,
SF2 mapper latch, copier header and bit reversal. Raw offsets and raw bytes stay
distinct from decoded instruction bytes. Static witnesses live in
`extensions.static.identities`; they have **no manufactured execution hits**.
Their original numeric documents are retained, and loading with `--image`
reverifies the original declarations or discovery derivation. The first adapter
supports individual HuCard and sandbox boot sources. Multi-source overlays and
CD-sector coordinates explicitly require separate adapters; a CHD file offset
is never treated as a cooked-sector offset.

Every instruction retains logical PC, all eight MPRs, encoded bytes and physical
fetch addresses. These remain distinct even when a PC or physical bank repeats.
By default, `source_offsets=null` and no instruction-to-file ranges are inferred:
the full identity list can be useful while the byte map remains unknown.

For a genuinely linear source view, an explicit caller hypothesis is available:

```sh
python -m pcerecomp coverage-export .local/linear.bin --capture .local/capture.json --physical-base 0x100000 --out .local/linear-atlas.json
```

This projects each fetched physical address by subtracting the supplied base.
All bytes of a linked instruction must be in bounds and match the source file.
Unmapped instructions remain in the identity list. Exact byte agreement does
not prove that the assumed mapper, loader or disc relationship is correct;
`extensions.projection` retains that limitation. Use the separate
[disc-origin observer](DISC_ORIGINS.md), [CD load maps](CD_LOADS.md) and
[live overlays](LIVE_OVERLAYS.md) for their own source-qualified contracts.

## Interchange and provenance

### Combine maps without losing their original meaning

```sh
python -m pcerecomp coverage-compose .local/foreign.json .local/static.json .local/observed.json --image .local/game.pce --out .local/combined.json
python -m pcerecomp coverage-view .local/combined.json --image .local/game.pce --out .local/coverage.html
```

Composition accepts up to 32 original atlas layers for the exact same source.
Canonical duplicate layers count once. Nested compositions are refused: supply
their original layers explicitly. The loader retains each complete original
document and hash, rederives all intervals and contributor references, and
rejects conflicting source mappings or same-input counts. Historical identity
contributions from the same original input count once; independent captures
remain independent windows, not deduplicated execution. Original history-stage
selection policies are preserved in their layers.
The complete result retains the atlas's 64 MiB bound. Distinct original bodies
are budgeted before merging, and identity-union growth stops at the supported
limit. This is not permission to assemble 32 independent 64 MiB graphs.

Combined byte ranges union their labels but have empty aggregate counts.
The viewer exposes each original range's counts through contributor links and
an original-layer selector. If any layer leaves an identity unmapped, the
combined identity remains unmapped; an agreeing projection is still available
in its original layer. This report cannot authorize native emission.

The dark viewer also offers a whole-source overview, precise offset zoom,
separate hit-free static witnesses and paginated instruction search. Search
builds a bounded lightweight index in asynchronous slices, cancelling obsolete
queries instead of repeatedly serializing every context on each keystroke.
The exact canonical JSON download remains unchanged, including U64 counters.

JSON format is `pce-coverage-atlas-1`, schema 1. Canonical encoding is compact,
sorted-key ASCII JSON plus LF. Admission checks strict fields, bounds, range
ordering, full identity uniqueness, MPR/physical fetch agreement and per-input
contribution sums. Loading with the source path also rechecks its digest/size
and every explicit instruction byte witness.

| Field | Meaning |
| --- | --- |
| `source` | Exact raw source binding and coordinates |
| `ranges` | Sorted, nonoverlapping start/length intervals with multiple nature and evidence labels and reported counts |
| `identities` | Full instruction contexts, optional explicit source offsets, historical tier hits and original contributions |
| `inputs` | Original input kind/hash/size and metadata, including supported per-input ABI/origin/policy |
| `producer` | Reported producer identity; a label is not authenticated authorship |
| `extensions` | Projection assumptions and retained foreign-format lineage |

Absent ranges are unknown. Explicit `nature=["unknown"]` is also unknown;
conflicting or mixed labels remain visible rather than being resolved into
certainty. Labels such as observed, static, forced, probable and inferred retain
different meanings. A reported `native_hits` count is historical input data,
not proof that the displayed bytes ran natively in a newly qualified package.
Overlapping capture windows are not deduplicated execution. Histories retain
their [original selection and accounting](OBSERVATION_HISTORY.md).

These documents contain instruction bytes and may contain private input
metadata. Keep JSON, PNG, HTML and analysis reports private. The complete source
media file is not embedded by atlas export, but an atlas is still code-bearing.

## PNG and deepeel compatibility

PNG export embeds the exact canonical atlas under `pce_coverage_atlas`. Its
small sampled preview is not the interchange authority; importing the embedded
atlas preserves complete labels, identities and input provenance. No GPU is
used to construct the image.

Foreign deepeel PNGs are also supported with an explicitly supplied source file.
The importer understands bounded `dpCv` classifications and optional `dpCh`
evidence/count channels, `dpFi` first-seen metadata and `deepeel_meta`.
Foreign labels/counts remain `external-unverified`. The supplied source hash
binds the caller's selected file; the foreign PNG does not authenticate that
choice. Its 16 KiB transport framing is not a HuC6280 MPR bank model.

To include legacy channels when exporting a new PNG, select
`coverage-export ... --format png --deepeel-compat`. Existing imported atlases
can be exported through the Python API below. The PNG retains the complete
canonical atlas alongside a `pce_coverage_compat` report. This reports preserved
channels, omitted keywords, representation hashes and losses. A conservative
legacy map is lossy: multiple labels, full contexts and modern provenance do not
fit its class vector. Do not describe legacy compatibility as an exact conversion
of every modern field.

Original foreign metadata payloads are retained byte-for-byte only within a
4 MiB aggregate raw-payload allowance. Larger/unretained payloads keep exact
keyword, SHA256 and size lineage without the raw bytes. Compatibility export
reports those omissions explicitly; it cannot reconstruct absent original
channels from their hashes. The original foreign PNG is not embedded wholesale.

```python
from pcerecomp.coverage_atlas import export_atlas, load_atlas, write_atlas
from pcerecomp.coverage_png import import_png, export_png
from pcerecomp.coverage_viewer import write_viewer

atlas = import_png(".local/foreign.png", ".local/source.pce")
write_atlas(atlas, ".local/imported.json")
export_png(atlas, ".local/compatible.png", deepeel_compat=True)
write_viewer(atlas, ".local/viewer.html")
```

Other APIs are `validate_atlas(value, source_path=None)`,
`canonical_bytes(value)`, `export_atlas(source_path, *, capture_path=None,
history_path=None, physical_base=None)` and `load_atlas(path, source_path=None)`.
`import_deepeel(path, source_path)` explicitly selects foreign import.
Canonical bytes include terminal LF; the viewer's download preserves them exactly.

## Local interactive viewer

Open the generated HTML as a local file. It contains its atlas, styles and
scripts with no server, CDN, fonts, uploads or external requests. It uses DOM/CSS
controls without WebGL/canvas or GPU probing. It does not launch a runtime or
touch saves. Metadata is inertly embedded and displayed as text; restrictive CSP
permits only the bundled script/style hashes and denies network connections.

Navigate raw offsets, nearby raw 8 KiB banks or smaller windows. Nature/evidence
filters dim map cells; residual search includes implicit gaps and explicit
unknown ranges. Selecting a range exposes original counts and explicitly linked
contexts. The separate paginated identity list retains unmapped contexts too.
It shows complete PC/MPR/source variants and original metadata, not a single
collapsed bank identity. Large U64 counters display exact decimal strings.

The map has at most 256 cells, nearby bank controls and paginated lists; an 8 GiB
sparse source does not allocate one UI element per byte. Summary counts separate
classified bytes from bytes without known classification. Mixed labels remain
in the inspector. Original range counts are not prorated or promoted to native
coverage when only part of a range is selected.

## Residual, padding and pointer advice

```sh
python -m pcerecomp coverage-analyze .local/atlas.json --min-gap 16 --max-regions 4096 --out .local/residuals.json
python -m pcerecomp coverage-analyze .local/atlas.json --image .local/source.pce --padding --min-padding 64 --pointer-range 0x100:32 --pointer-base 0x4000 --out .local/advice.json
```

`coverage_analysis.analyze_atlas(atlas, source_path=None, *, min_gap=1,
max_regions=4096, padding=False, min_padding=64, pointer_range=None,
pointer_base=None)` ranks unknown residuals by bounded size/neighbor heuristics.
Adjacent explicit unknown intervals and implicit gaps become one residual.
Output declares truncation when suggestions exceed the requested cap.

Byte analysis requires the exact bound source. Repeated `00`/`FF` runs are padding
hypotheses; they can still be code or data. Pointer inspection reads complete
little-endian 16-bit entries only from the explicit raw range (2..32768 even
bytes), subtracts the explicit caller base, and reports in-bounds targets and
existing labels. It does not infer CPU address mapping, executable permissions,
reachability or pointer-table semantics. Reports are private advisory artifacts;
no analysis command adds compiler roots or changes an atlas/source file.

## Bounds

| Resource | Bound |
| --- | --- |
| Raw source | 1 byte through 8 GiB; streamed source hashing |
| Canonical atlas | 64 MiB |
| Ranges / complete identities | 1,048,576 each |
| Original input references | 8192 |
| Nature/evidence labels or range count fields | 64 each |
| PNG / aggregate metadata | 128 MiB / 64 MiB |
| PNG chunk / chunk count / pixels | 64 MiB / 65,536 / 67,108,864 |
| Foreign/compatibility padded legacy frame | 64 MiB |
| Retained original foreign raw payloads | 4 MiB aggregate |
| Advice suggestions | Default 4096, at most 65,536 |

All bounds apply together. A valid atlas does not promise unlimited memory,
whole-game coverage or that every optional legacy bridge representation fits.
For actual input-driven discovery, use [bounded input exploration](INPUT_EXPLORATION.md)
and retain its fresh capture receipts separately.

## Independent PNG reader check

The unchanged pinned m0boy `recompiler/src/codegen/deepeel_png.cpp` and header
were compiled with LLVM-MinGW and the existing miniz zlib-compatibility API.
Seven authored reader cases check conservative `dpCv` and `deepeel_map`
payloads, correctly reject a coverage-text request when no `deepeel_cov` was
invented, restore unchanged imported authored legacy `dpCv`/`deepeel_cov`
payloads byte-for-byte, and reject a bad CRC.

This qualifies that bounded container-parser interchange, not a game, m0boy's
compiler, native execution or hardware behavior. Actual TCP discovery remains
separate evidence.

## References and adoption decisions

The interchange research credits r043v's
[deepeel](https://github.com/r043v/deepeel) at
[`a905051`](https://github.com/r043v/deepeel/tree/a9050514293c2e82f5f89faf8fc9d61745f1fdce),
especially [map transport](https://github.com/r043v/deepeel/blob/a9050514293c2e82f5f89faf8fc9d61745f1fdce/src/report/map.c),
and [m0boy](https://github.com/r043v/m0boy) at
[`1725a80`](https://github.com/r043v/m0boy/tree/1725a80847851dfa08584a48af3240b1ae5f5067).
The toolkit uses its own implementation and retains the boundaries below.

| Reference idea | Toolkit decision |
| --- | --- |
| Byte maps and evidence channels | Advisory source-bound atlas, PNG interoperability and offline viewer |
| Residual/padding/pointer suggestions | Explicit raw-coordinate hypotheses; never automatic code admission |
| Input exploration | Persisted input-only forks with exact package/checkpoint bindings; see the explorer guide |
| Context-first planning, [m0boy PCE emitter](https://github.com/r043v/m0boy/blob/1725a80847851dfa08584a48af3240b1ae5f5067/recompiler/src/system/pce/emitter.cpp) | Already present in our full-MPR stable/shared layouts; no duplicate context collapse |
| Fast-mode dead-flag elimination | Not adopted into strict per-instruction IRQ/checkpoint/callback semantics without a separate proven observation contract |
| Foreign unsupported CD/runtime behavior | Not transplanted; existing explicit device support/refusals remain authoritative |

The [authored coverage/explorer example](../examples/coverage-explorer/README.md)
documents a reproduction path. Its model inputs and any actual TCP retirements
remain separate evidence; this guide makes no new live-run or hardware claim.
