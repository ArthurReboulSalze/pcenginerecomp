# System Card routine replacement

A finished CD port should eventually run from the player's own disc without a
System Card BIOS file. The BIOS stays a developer input for building and for
verification. This document covers the first milestone of that work: an
opt-in replacement of individual jump-table routines, each one checked call by
call against the real firmware.

Replacement is off by default. Nothing here changes a package that does not
declare it, and nothing here supplies a service the package did not list.

## Declaring services

```toml
[boot]
mode = "system-card-reset"
profile = "super"

[firmware_services]
card = "super-3.0"
services = ["ex_dspon", "ma_mul8u"]
```

The section requires the hashed Super System Card: either its reset boot, or a
payload sandbox with `[bios]`, which maps the card's ROM banks `$00-$1F` (enough
for the milestone-1 routines, which use no Super System Card RAM). It also
requires the hardware recorder profile and excludes title adapters. Preparation recipes accept the
same section and copy it into the consumer. The declared section is part of the
checkpoint context, so a checkpoint made with services is not silently resumed
without them.

The host receives `--firmware-services NAME[,NAME...]`. A call is replaced only
at logical PC `$E000-$E0FF` with MPR7 = `$00`, at the entry of a listed service.
Every other jump-table entry, and every BIOS address that is not an entry, keeps
running the real firmware. The entry must have MPR0 = `$FF` and MPR1 = `$F8`
(the System Card's own zero-page and stack mapping), T clear, and, for the
arithmetic routines, D clear. Anything else stops with an explicit fault.

## What a replacement reproduces

A replacement reproduces the routine's whole observable effect, in the
interpreter's own instruction semantics:

- A, X, Y, SP, P, all eight MPRs and the TAM/TMA latch;
- every bus write in order, including the bytes a routine leaves on the stack
  below SP and its zero-page scratch;
- the cycles the routine retires, charged once when it returns.

A replaced call is one *service retirement*. It advances `cycles` and `ticks`
and the devices, then samples interrupts, but it is not a native or interpreted
instruction step: `native_steps`, `interpreter_steps` and `rti_steps` do not move, and code
captures do not count it. The final report and the TCP `status` reply carry
`firmware_services` with the number of calls of each service.

Device time advances per modeled instruction, as in the real routine. Each
instruction's accesses happen at its start tick, its documented cycles advance
the clock, and the next instruction starts with devices synced and interrupts
sampled. Stores to device registers use the interpreter's timed write, so PSG
stores flush their base clocks the same way. One difference is deliberate and
visible to verification: an interrupt that the real routine would take inside
the call is taken at the return address instead, because a replaced call has no
real PC to interrupt.

Scripted input is not deferred the same way. The host applies input-script
events before every real instruction, and before each instruction a replaced
routine models (`Bus::service_boundary`), so a press due inside an `ex_joysns`
call reaches exactly the port reads after it. The host derives the event in
force from the tick alone, so the verifier's rewind to a call entry restores the
earlier buttons before the replacement runs.

## Services

| Entry | Name | Effect |
| --- | --- | --- |
| `$E05A` | `ex_getver` | X, Y = the card's version bytes |
| `$E05D` | `ex_setvec` | A = 0-5: vector A at `$2200+2A`; A = 6: reset hook `$2284` |
| `$E08D` | `ex_bgoff` | Clears bit 7 of the CR shadow `$20F3` |
| `$E090` | `ex_spron` | Sets bit 6 of `$20F3` |
| `$E096` | `ex_dspon` | Sets bits 6 and 7 of `$20F3` |
| `$E099` | `ex_dspoff` | Clears bits 6 and 7 of `$20F3` |
| `$E0B4` | `ex_binbcd` | A (0-99) to BCD; 100 or more sets C and leaves A |
| `$E0BD` | `ma_mul8u` | `_cx = _al * _bl`, through the card's banked arithmetic |
| `$E069` | `ex_scrsiz` | Map-size bits 4-6 of the MWR shadow `$2242`, then VDC R9 |
| `$E06C` | `ex_dotmod` | The other MWR bits of `$2242`, then VDC R9 |
| `$E072` | `ex_imode` | VRAM increment bits 3-4 of the CR high shadow `$20F4` from A, then R5 high |
| `$E075` | `ex_vmode` | Increment chosen from the MWR access width, then R5 high |
| `$E078` | `ex_hmode` | Clears both increment bits, then R5 high |
| `$E07E` | `ex_rcron` | Sets the raster-compare IRQ enable (bit 2 of `$20F3`), then R5 low |
| `$E081` | `ex_rcroff` | Clears it, then R5 low |
| `$E084` | `ex_irqon` | Sets the VBlank IRQ enable (bit 3 of `$20F3`), then R5 low |
| `$E0A8` | `ex_setrcr` | X:A to RCR (R6) |
| `$E0AB` | `ex_setred` | X:A to MARR (R1), then selects VRAM data (R2) |
| `$E0AE` | `ex_setwrt` | X:A to MAWR (R0), then selects VRAM data (R2) |
| `$E09F` | `ex_sprdma` | SATB DMA source (R19) from `$2214`/`$2215` |
| `$E0A2` | `ex_satclr` | Clears the 256-word sprite table at `satb_addr` and resets the slot `$2216` |
| `$E0A5` | `ex_sprput` | Writes the entry at `$2217-$221E` to slot `$2216` and advances it; a full table sets C |
| `$E06F` | `ex_scrmod` | Screen mode from A (bits 0, 2), X (width in tiles) and Y (height): VDC R10-R14, the VCE dot clock and MWR via `ex_dotmod`'s body. Out of range: mode 0, 32x30, then A = 1 and C set |
| `$E0C9` | `ma_div16u` | `_cx = _ax / _bx`, remainder in `_dx`, through the card's banked arithmetic; a zero divisor clears `_cx` and leaves `_dx` |
| `$E063` | `ex_joysns` | Reads the five multitap ports: `$2228+n` held, `$2232+n` previous, `$222D+n` newly pressed. With the pad's `$2227` bit set, newly pressing SELECT while holding SELECT+RUN sets `$E7` bit 7 and jumps through the reset hook `$2284` (no return) |
| `$E04B` | `bm_free` | Free backup-RAM bytes in `_cx`, less one entry header, floored at 0 |
| `$E04E` | `bm_read` | Reads `_cx` bytes at offset `_dx` of the entry named at `_ax` into `_bx`; A = 0 done, 1 not found, 2 bad checksum |
| `$E051` | `bm_write` | Writes `_cx` bytes from `_bx` at offset `_dx` of the entry named at `_ax`, creating or growing it; A = 0 done, 1 no room |
| `$E057` | `bm_files` | The name (12 bytes) and data length of entry `_al` into `_bx`; A = 1 past the last entry |
| `$E02D` | `cd_fade` | The fade command, A bits 0-3, to `$180F` |
| `$E042` | `ad_stop` | Stops ADPCM playback (clears `$1802` bits 2-3 and `$180D` bits 5-6) and its state at `$229D-$22A0`, `$22A5` |
| `$E045` | `ad_stat` | X = busy (`$180C` bit 0, else `$1803` bit 2), A = playing (`$180D` bit 5, else `$180C` bit 3) |
| `$E006` | `cd_base` | Base sectors at `$2274`/`$2277` (`_cl` bits 1/0 keep each): LBA `_al:_ah:_bl` (`_bh` = 0), BCD MSF (`_bh` bit 6, converted in card bank 1), or the start of track `_al` from the drive's TOC. Resumable |
| `$E009` | `cd_read` | Sector `_cl:_ch:_dl` (plus the base `cd_base` set) by type `_dh`: 0 `_ax` bytes to CPU memory at `_bx`; 2-6 `_al` sectors to bank `_bl` mapped at MPR `_dh`; `$FE` `_ax` bytes / `$FF` `_al` sectors to VRAM at `_bx`; A = 0 or the drive's error. Resumable |
| `$E012` | `cd_play` | CD-DA from `_al:_ah:_bl` to `_cl:_ch:_dl`, each as LBA, MSF or track by bits 6-7 of `_bh`/`_dh`; `_dh` bits 0-2 the play mode. Resumable |
| `$E033` | `ad_trans` | `_al` sectors from `_cl:_ch:_dl` into ADPCM RAM at `_bx` (`_dh` nonzero continues at the current address); A = 4 while ADPCM is busy. Resumable |
| `$E036` | `ad_read` | `_ax` bytes of ADPCM RAM at `_cx` to `_bx`: `_dh` = 0 CPU memory, `$FF` VRAM, 1-6 bank `_bl` mapped at MPR `_dh`; other `_dh` returns A = `$22`. Resumable |
| `$E03F` | `ad_cplay` | Streams `_al:_ah:_bl` sectors from `_cl:_ch:_dl` at rate `_dh`: the first 32 through `ad_trans`, then playback, continued by the card's interrupt handler. Resumable |
| `$E07B` | `ex_vsync` | `CLI`, VBlank IRQ on, then waits for the frame counter `$2241` to change. Resumable |
| `$E889` | `irq_vdc` | The card's VDC interrupt handler (vector `$FFF8`): VBlank (frame counter, CR/scroll, colour command, joypads, the game's VSync hook) and raster (scroll, the game's raster hook), ended by `RTI`. Resumable; calls out to game hooks |
| `$E6CC` | `irq_timer` | The card's timer handler (vector `$FFFA`): acknowledge, then once at a time `CLI` and the PSG driver when `$E7` = 0; `$F5` bit 2 hands the interrupt to the game at `($2204)`. Resumable |
| `$E74F` | `irq_cd` | The card's CD/ADPCM handler (vector `$FFF6`): drive and ADPCM interrupt sources for the CD routines' transfers and `ad_cplay` streaming; `$F5` bit 0 hands it to the game at `($2200)`. Resumable |
| `$E0D8` | `psg_bios` | The card's PSG driver interface, function `_dh` < 21 (on/off, init, bank, track, wave/envelope tables, tempo, play, status, stop, volume, fade) through its dispatch table into card bank 2; X, Y and MPR6 kept. Resumable |
| `$E060` | `ex_getfnt` | The glyph of Shift-JIS code `_ax` (16x16, or 12x12 with `_dh` bit 0) into `_bx`, read from the card's font banks mapped at MPR3/4 or MPR5/6; a code outside the font returns A = 1. The glyph bytes are card ROM data (#129). Resumable |
| `$E0E4` | `ex_colorcmd` | The palette request at `$221F`: bit 0 clear writes, set reads, 16-colour sets between RAM (`$2220`/`$2222` background, `$2223`/`$2225` sprites) and the VCE through a TIA/TAI stub it builds at `$2286`; clears the request |

Each VDC access also costs the HuC6280's one extra cycle, which the replacements
reproduce through the interpreter's timed write path. Each VCE access
costs one extra cycle as well. A block transfer inside a routine (`ex_colorcmd`'s
TII and its stub's TIA/TAI) runs through the interpreter's own transfer, with
its stack pushes, setup cycles and per-byte device timing. Milestone 1 covered the
first eight routines; milestone 2 adds the VDC and VCE routines; milestone 3 adds
`ma_div16u`, `ex_joysns` and the backup-RAM routines Ys III calls; milestone 4
starts with the CD/ADPCM routines that never wait on the drive. Routines that wait on the
drive or ADPCM with interrupts enabled are resumable (below); All six (`cd_base`,
`cd_read`, `cd_play`, `ad_trans`, `ad_read`, `ad_cplay`) share one table of 1,229
card instructions (65 of them in card bank 1, which `cd_base` maps at MPR6), and
the shared instruction layer reproduces the interpreter's decimal-mode `ADC`/`SBC`.
`psg_bios`, `ex_vsync`, `ex_getfnt` and the card's three interrupt handlers
followed. A boot that starts at the disc's IPL is a later milestone. A payload
sandbox can run without the BIOS file using the card data below; a reset boot
still requires the hashed BIOS.

### Backup RAM

The four `bm_` routines share the card's open and close. Open saves all eight
MPRs at `$22B5`, maps BRAM bank `$F7` at MPR4, drops to the slow clock, masks
interrupts and unlocks BRAM through `$1807`; a volume without the `HUBM`
signature closes again and returns A = `$FF`. Close restores the MPRs, locks
BRAM by reading `$1803`, returns to the fast clock and busy-waits on the VDC
status for the next VBlank edge before `CLI`, so one call takes most of a frame
(about 5,800 to 107,000 cycles in the verification below). The replacements run
that wait instruction by instruction against the real VDC status. User buffers
are reached the card's way, through the saved MPRs mapped at `$A000`. Like the
card, `bm_read` and `bm_write` treat a zero length as 65,536 bytes.

### Resumable routines

The table covers card bank 0 and, at `$C000-$DFFF`, the bank at MPR6: bank 1
for `cd_base`'s BCD conversion and bank 2 for the PSG driver, each a separate
table that refuses any other bank. The card's `JMP ($xxxx,X)` dispatches use
constant copies of its three tables (`psg_bios`'s 21 functions and the driver's
48 command bytes `$D0-$FF`, twice), bounded as the dispatch code bounds them; an
index outside a table stops.

A routine that waits with interrupts enabled cannot defer its interrupts to the
return: a CD or ADPCM wait can span frames, and the game's VSync handler must
run on time. A resumable replacement is written as one case per card
instruction, keyed by the instruction's card PC, and its dispatcher checks every
instruction boundary for a due interrupt. When one is due it stops there with
the CPU at that card PC and takes the interrupt exactly as the hardware would:
the handler sees the same pushed PC and flags as with the real card. The service
keeps a *suspension* (service, card PC, SP and the routine's own open
subroutine calls); when the handler's RTI returns to that PC with that SP, the
replacement continues from the same instruction. The TCP `status` and the final
report count `suspended` and `open_suspensions`.

A call to code the table does not model *calls out*: the CPU goes to that
code with the return address on the stack, and a suspension resumes the
routine when it returns. That is how the VDC handler runs the game's hooks
(`JMP ($2208)`, `($220A)`; `$2202` replaces the whole handler and returns by
its own `RTI`), while the card's own PSG driver (bank 2, entered from `psg_bios` and from the
timer or VDC handler) is part of the table. The status and final report count
`called_out`. An interrupt handler service (`irq_vdc`) is entered at its
vector target and ends with `RTI`, which restores the flags including T.

Suspensions are host state and are not serialized. After a checkpoint restore
taken inside a handler, the RTI lands on the card PC and, with a BIOS present,
the real routine finishes the call from identical machine state. The verifier
compares only calls that the real routine finished without an interrupt; for
interrupted calls the evidence is a replace-mode run against the real run.

## Card data: the BIOS at build time only (#129)

The replacements still read some card data through the bus: the interrupt
vectors, a few bank-0 tables (pad masks at `$E51D`, the `ex_getfnt` row table at
`$F297`, `ex_colorcmd`'s read stub at `$E5F0`, the version bytes at `$FEDB`),
the PSG driver's tables in bank 2, and the 16x16 and 12x12 fonts that
`ex_getfnt` copies (banks 8-31; the 16x16 font starts at bank 8, the 12x12 at
bank 24). The highest glyph indices (up to 6,252, measured on the real card)
run past the 256 KiB card into its mirror at banks `$20-$26`, which reads card
banks 0-6, so those are included as well. Those 31 banks (all but bank 7) are
the *card data*. Extract them from the player's own BIOS at build time:

```
python -m pcerecomp.card_data BIOS NEW_CARD_DATA
```

It accepts only the USA Super System Card 3.0 the replacements were verified
against (by SHA-256), never replaces an existing file, and prints the
`[card_data]` entry (`path`, `sha256`) for the consumer descriptor. The asset is
private, like the BIOS; the toolkit holds only the bank list.

A payload sandbox may declare `[card_data]` in place of `[bios]`, with
`[firmware_services]`. The host (`--card-data`) maps the 31 banks as card ROM
and leaves bank 7 (and, with a System Card profile, its mirrors) unmapped, and
it refuses to execute any code in the card or its mirrors: a routine without a
replacement stops with `System Card code at $XXXX has no replacement`, never
runs from the data. Verification (`--firmware-verify`) still needs the real
card.

### Boot state: a disc boot without the BIOS file

A System Card reset boot runs the card's own boot code, so it needs the BIOS.
Instead, capture the machine once, at build time, as the real card hands over
to the game, and start every later run from there on card data:

1. **Capture**: `prepare_launch(..., boot_state_out=NEW_FILE)` (host
   `--boot-state-out`) on a Super System Card reset boot with its BIOS. At the
   first instruction fetched from outside the card (and its mirrors) and work
   RAM, where the card runs its own stubs, the host writes the boot state and
   stops with `stop = "boot_state"`. The file holds the machine's CORE with
   every ROM bank zeroed (no card byte), the BIOS digest, the digest of the card
   data that BIOS gives, the disc digest, and the capture PC, MPRs and ticks,
   followed by a SHA-256 of the whole file. It is never overwritten.
2. **Run**: a consumer declares `[boot] mode = "card-data-boot"`, `profile =
   "super"`, with `[boot_state]`, `[card_data]` and `[firmware_services]`, and
   no `[bios]`. The host (`--card-data-boot BOOT_STATE CARD_DATA STEPS TICKS
   TIER`) configures the Super System Card machine with the card data, checks
   that the card data and disc are the ones the boot state was captured with,
   and restores it. The restore validates every device and memory setting as an
   ordinary checkpoint restore does, takes the ROM bytes and card-bank layout
   from the card data, and refuses a file that stores ROM bytes.

**Saves.** BRAM is device memory, so it is part of the boot state. The capture
refuses `--bram`, which means a boot state never carries a player's save: it
holds the BRAM the card left at handoff, starting from blank. On a card-data
boot, `--bram` is loaded after the restore and replaces that BRAM, as if the
save had been in BRAM from power-on. `--bram-out` exports it as usual. Every
`bm_*` routine is replaced, so BRAM input and output never need card code.

Persistent save sessions (`run(..., save_root=, save_namespace=,
save_contract=)`) accept a card-data boot. Its save identity is the identity of
the BIOS build it was captured from:

- the boot is `system-card-reset`/`super`;
- the BIOS digest is read from the boot state's verified header;
- the disc and TOC are the descriptor's own.

So existing saves carry over between the BIOS build and the card-data build
without migration. The identity is refused in three cases: the boot state is
damaged, its card-data digest is not the descriptor's card data, or it was
captured with another disc.

Evidence that loading the save after the restore is faithful: the real Super
System Card 3.0 boots to its title screen with identical CPU state, frame and
untouched BRAM whether BRAM is blank, formatted or holds a save. That run does
not cover the disc's IPL path after Run is pressed; a consumer's BIOS-versus-
card-data comparison with a real save covers that.

**Preparing one.** `prepare_project` builds a card-data consumer from a
recipe with `[boot] mode = "card-data-boot"`, `profile = "super"`,
`[boot_state]`, `[card_data]` and `[firmware_services]`, and no `[bios]`. The
module must be CD loads, a source set or an overlay library. This consumer is
built separately from its BIOS build. A build receipt binds the descriptor it
was built from, so the two builds never share one.

**Declared roots.** Declarations that bind the disc admit a card-data boot
unchanged: CD loads, CD source-set members and overlay libraries. Declarations
read from the card ROM itself (direct System Card roots, or a source-set `bios`
member) are refused explicitly, because a card-data boot never runs card code.
Machine contracts (save identity, overlay and CD resident snapshots, overlay
package bindings) see a card-data boot as its BIOS build, through
`project.bios_build_machine`.

Evidence: every private probe driver ran twice in replace mode, with the BIOS
and with the card data. The seven that use only replaced routines end in
identical host state (up to 132,273 replaced calls and 80,775 interrupts taken
inside them); the three that call a routine without a replacement (`bm_format`,
`ad_write`, `cd_pause`) stop there with the explicit refusal.

The card is mirrored through banks `$20-$7F`, so the highest glyphs read card
banks 0-6 through the mirror; with card data those reads find the same bytes as
with the BIOS (an authored-card test checks the mirror).

## Verifying against the real firmware

`prepare_launch(..., firmware_verify=NEW_JSONL)` adds `--firmware-verify`. The
services are then not used to run the game. At each call of a listed service
the host:

1. records the machine state at the entry;
2. lets the real routine run through the ordinary host loop until it returns
   to its caller, with every input-script, frame and capture hook still firing,
   while logging each software data access;
3. rewinds to the entry, runs the replacement with the same logging, and
   compares;
4. restores the real end state, so the run always continues on what the real
   firmware did.

The comparison covers every register, flag, MPR and the latch, retired cycles
and ticks, and the ordered list of writes plus I/O-bank and VDC-port reads.
Work-RAM and ROM reads have no effect and are not compared. Each call is one
JSONL record with `result`:

| Result | Meaning |
| --- | --- |
| `matched` | Identical effect |
| `mismatched` | The first differing field in `difference`, with both access lists |
| `interrupted` | The real routine took an interrupt; not comparable, not counted as verified |
| `unreturned` | No return within the step bound (20,000,000 interpreted steps) |
| `called_out` | The replacement handed control to a game hook or unmodeled code; not comparable |

The final report's `firmware_services` carries the per-service counts. A
consumer qualifies its service set on its own routes: a service is verified for
a route when every call is `matched` or `interrupted`, with at least one
`matched`. Verification is a diagnostic run. It excludes bus traces,
disc-origin discovery and branch evaluation, and its log holds at most
1,048,576 calls.

## Coverage report

The TCP `status` and the final report's `firmware_services` show three things
per run:

- **Replaced:** in replace mode, the calls to each declared service.
- **Verified:** in verify mode, each declared service's counts by result.
- **Unreplaced:** in both modes, the entries into System Card routines that
  the run did *not* declare.

An unreplaced entry is one of these, entered under MPR7 = `$00`:

- a jump-table slot (`$E000`-`$E0FF`, every three bytes) that holds `JMP abs`. The
  Super System Card's reset vector is `$E0F3`, and its NOP padding through `$E0FF`
  is the card's own reset code, so it is not counted;
- the entry of a routine or interrupt handler the toolkit models.

`unreplaced` maps each one to its count. It is named when the toolkit models
the routine (for example `"irq_vdc": 3600`), and otherwise keyed by its entry
(`"$E0F3": 2`). Only the entry instruction counts, so a routine's internal
code and other memory identities at the same PC are not counted.

With the BIOS present, those routines run the real card. That makes a BIOS run
the way to find what a consumer's service set misses before it moves to card
data, where the same entries stop the run. A set is complete for a route when
its BIOS run reports `unreplaced: {}`.

## Sources and limits

The routine contracts follow the System Card jump-table documentation collected
by the HuC/HuCC project ([pce-devel/huc](https://github.com/pce-devel/huc)) and
the [System Card offset table](https://stum.de/2025/pcenginebiosoffsets/). The
call-by-call method follows [YsRecomp](https://github.com/Fabiano-Gelain/YsRecomp)
and its [PCERecomp](https://github.com/Fabiano-Gelain/PCERecomp) library (MIT),
which verify their 43 routines against the real BIOS in recorded sessions; no
code is copied from either. Exact flags, stack bytes and cycle counts come
from the real Super System Card 3.0 as measured by this verification, not from
a description.

A private run against the real USA Super System Card 3.0 matched all 4,889
calls of an authored driver (4,950 with the sprite-table routines). It sweeps every `ex_binbcd` input, 3,328 `ma_mul8u`
operand pairs, every `ex_setvec` slot, the display and version routines, and the
VDC register routines (all 256 inputs for the MWR and increment routines). See
[STATUS.md](STATUS.md).

Public tests use hand-derived expected values and short authored stand-in
routines, never System Card bytes. Agreement on an authored fixture shows the
comparison works; agreement with the real firmware is private evidence from a
consumer's own routes.
