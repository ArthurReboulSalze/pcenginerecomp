# Audio output

The runtime can produce **44,100 or 48,000 Hz signed 16-bit stereo PCM** from PSG,
MSM5205 ADPCM and read-only CDDA sources. The optional SDL3 host can play it;
both runners can explicitly capture a bounded WAV. Runtime **ABI 15** includes
the guest CDDA source clock, cursor and sample latch alongside held PSG DAC,
synthesis, decoder and output state. ABI-12/13/14 captures remain valid offline inputs, but native modules must be
re-emitted and rebuilt with the new runtime. This is a digital reference profile, not a qualified model
of the console's analog output circuit or a complete game's sound.

## Runner controls

Append these options to a valid payload/mapping/firmware/disc invocation:

```text
--audio-output on
--audio-out .local/new-audio.wav --audio-frames 44100
```

The second line requests at most one second of WAV data at the default rate.
Audio files contain PCM format 1, two channels, 16-bit little-endian samples
at the selected output rate. Each
frame is one left/right pair. The output must be new and distinct from every
input or other output. Capture does not replace, append to or modify inputs.
Create its parent directory first; the runner does not create directories.

| Option/default | Behavior |
|---|---|
| Desktop, no audio option | Generate PCM and attempt the default SDL playback device |
| Headless, no audio option | Disable PCM output; guest CDDA sample-latch clocks remain active |
| `--audio-output on` | Explicitly enable synthesis; desktop device-open failures are fatal |
| `--audio-output off` | Disable PCM production and device output; preserve guest CDDA sample-latch semantics |
| `--audio-out NEW_WAV` | Enable headless PCM unless explicitly disabled; capture requires audio enabled |
| `--audio-profile raw\|filtered` | Default `raw`; `filtered` selects the source filters below; requires enabled audio |
| `--audio-rate 44100\|48000` | Default 44,100; 48,000 requires `filtered`; requires enabled audio |
| `--audio-timing gear\|legacy` | Default `gear`; correct ceiling-rational source edges and held PSG DAC observations; `legacy` reproduces the earlier path; explicit selection requires enabled audio |
| `--audio-frames N` | Requires WAV output; 1..120 seconds of selected-rate output frames; default 30 seconds (1,323,000 at 44.1 kHz, 1,440,000 at 48 kHz) |
| Desktop `--unthrottled on` | Mute device presentation while guest-clock PCM generation and explicit WAV capture continue |

The WAV limit caps capture, not guest execution. Later samples are omitted
and `wav_truncated` records that fact. Headless PCM generation does not open
an audio device. When the desktop's implicit default device cannot open, it
prints `PCE_AUDIO_DEVICE_UNAVAILABLE=...` and reports `device_open=false`;
it does not claim playback succeeded. Explicit `on` refuses that failure.
Unthrottled execution can run many guest seconds per host second, so speaker
output is muted in that mode. `audio_output.fast_forward_muted` reports the
policy. Muted device submissions count as dropped presentation frames; they
do not change source-frame counts, WAV samples or guest timing.

Consumer schema 1 optionally accepts `audio = "on"` or `"off"` in `[runtime]`.
Optional `audio_profile = "filtered"` and `audio_rate = 48000` require explicit
`audio = "on"`. Optional `audio_timing = "gear"|"legacy"` has the same requirement.
Omitting them selects raw 44.1 kHz with gear timing. See [CONSUMER.md](CONSUMER.md).

## Source clock and held DAC timing

The default `gear-v1` source timing observes sample `n` at
`ceil(n*21477273/44100)` master ticks: 488, 975, 1462 and so on. It starts with
no sample at tick zero. Exact rational-period boundaries are not delayed:
sample 14,700 is due at tick 7,159,091. Register accesses synchronize existing
sample edges before applying the write, so a write at an exact sample tick
affects later samples. The host clock and selected output rate do not drive
these observations.

Each PSG channel holds its own signed stereo DAC values. Positive PSG clocks
refresh them from oscillator/noise/DDA state and current gains. A register write
with no elapsed PSG clock can leave the previous value audible; waveform-memory
writes and DDA-falling transitions apply the documented immediate waveform
update. `Psg::held_sum()` / `held_pcm()` expose these clocked observations.
The analytical `sample_sum()` / `sample_pcm()` getters remain available without
advancing time.

Explicit legacy timing retains the earlier floored sample edges (487, 974,
1461...) and immediate analytical DAC observations. Raw and filtered profiles
can each use either timing. Legacy output retains its previous JSON shape;
gear timing adds `audio_output.timing = "gear-v1"`. PCM hashes and source
activity counters may differ between timings even with identical CPU/device
state, so audio regression comparisons must name the timing as well as the
filter and output rate. The filtered profile's raw-source projection refers
to the selected timing, not necessarily an earlier legacy baseline.

## Filtered presentation profile

For reusable domain-aware sample comparisons and the explanation of the 144
previously retained raw-versus-HPF differences, see [AUDIO_TRACES.md](AUDIO_TRACES.md).

The opt-in `filtered-v1` profile leaves guest clocks and source observations
unchanged. It processes the existing 44.1 kHz source stream, then optionally
converts it to 48 kHz. It does not reconstruct source transitions lost before
those observations or remove aliases already folded into them.

PSG filtering receives the **unclipped channel sum multiplied by 0.5**, retaining
half-sample precision. Each side uses the DC blocker
`y[n] = x[n] - x[n-1] + 0.9985*y[n-1]`, then clamps and truncates to signed 16-bit.
ADPCM uses its held unsigned 12-bit decoder value even after playback stops:
`x = (decoder - 2048)*10`, a DC blocker with feedback `0.997`, followed by
`lowpass += 0.4*(y-lowpass)`. Its fader gain approaches the target as
`gain += 0.003*(target-gain)`, initially one, before sample truncation/clipping.
These equations use separately rounded IEEE-754 binary32 operations. ADPCM
reset clears these histories, including a reset pulse entirely between sample
edges. CDDA retains its original 44.1 kHz samples and fader without an extra
source filter. The toolkit keeps its existing one-third gain per source;
this is not Geargrafx's unity final mix or a measured console gain model.

At 44.1 kHz the filtered mix passes through without resampling. At 48 kHz an
authored **64-tap, 160-phase Q30 Blackman-windowed sinc FIR** performs the
160/147 conversion with a 20 kHz cutoff. Every phase has exact integer unity
gain. Signed rounding uses nearest with ties away from zero, followed by
16-bit clipping. The checked-in integer kernel defines the runtime; the
coefficient generator is not run during a build and host `libm` cannot alter
playback coefficients. The causal delay is **31 source frames**, about 0.70 ms.
After `N` source frames, exactly `floor(N*160/147)` output frames exist.
History starts at zero; no synthetic tail or implicit flush adds frames.

The filters and FIR retain history across PCM drains and presentation pauses.
Pause stops guest execution; clearing SDL queues does not reset DSP history.
New audio-output initialization starts a new history. Exact-build
[developer checkpoints](DEVELOPER_CHECKPOINTS.md) preserve these delay lines,
rational phase and pending PCM ring, together with held PSG DAC values and the
ABI-15 guest CDDA cursor, raw/post-fader holds, latch side/value/admission
timestamp and source phase. DSP storage remains opaque to consumers; the
checkpoint codec enumerates its fields without copying native objects.
Portable or cross-build audio-state migration is not implemented. Guest CDDA observations remain active with
PCM disabled; see [sample-latch semantics](CD_AUDIO.md#guest-sample-latch).

For filtered output, `audio_output.frames`, `mixed_nonzero`, `peak`, `pcm_hash`
and WAV data describe processed output frames. `psg_nonzero`, `adpcm_nonzero`
and `cdda_nonzero` retain their raw 44.1 kHz observation domains. The filtered-only
`processing` object binds the source frame count, raw mixed hash/peak/nonzero
count, selected filter/resampler versions, source rate, latency and the absence
of tail flushing. Legacy raw output keeps its original diagnostics exactly. Filtered
desktop host status additionally reports the queried input/device rates,
device channel count and numeric SDL sample format. SDL may still convert
the stream to the actual device format; those device samples are not the WAV.

## Clock and presentation ownership

`Bus::enable_audio_output()` enables the digital path before guest clocks
advance. `AudioOutput::advance_to()` schedules output from guest master ticks;
host audio consumption never advances the guest. CD transport, ADPCM events
and PSG clocks are advanced in timestamp order. `drain()` returns interleaved
numeric `int16_t` samples and leaves guest time unchanged.

The runtime queue holds at most **8,192 output stereo frames**. If a consumer does
not drain it, the oldest frames are dropped and counted. The SDL host accepts
at most **4,410 selected-rate frames** of pending stream input, clears stale queued input
on pause/resume and reports submissions, drops, clears and queue depth. That
bound describes SDL input storage, not operating-system/device latency.
The SDL audio thread never accesses guest state or decodes a disc sector.

Paced desktop presentation rebases missed frame deadlines instead of trying to
refill old host-time debt with a burst of PCM. This leaves the 4,410-frame input
budget, overflow clears, pause/resume clears and strict drop accounting intact.
Host-only final `desktop` telemetry reports `pacing_late_rebases`, last/maximum
lateness in nanoseconds and clock discontinuities. The existing `pacing_resets`
counter retains its long-lateness (>250 ms) or large-jump meaning; an
unrepresentable host deadline is also reported as a reset. These counters
are not canonical guest/checkpoint state. Avoiding an overflow clear does not
prove device underrun-free or audible playback under arbitrary host stalls.

Each source contributes one third of its signed digital value. ADPCM is mono
and contributes equally to both channels; PSG balance and CDDA's stereo
channels remain separate. The existing CD fader is applied to its selected
source before summation. Fixed gains, integer truncation and clipping are
presentation policy; they do not claim the original console's analog levels.

## Digital sources

These raw digital observations remain available unchanged. The filtered
presentation stages above consume the same source timeline separately.

**PSG.** The selected centered HuC6280A profile clocks six waveform channels
at one PSG cycle per six master ticks, with waveform, DDA, stereo balance,
noise and LFO state. Digital output uses a fixed integer gain table. Ordinary
waveform periods **1â€“5** use the mean of all 32 waveform entries to suppress
instantaneous ultrasonic aliases. The centered mean numerator is
`2 * sum(waveform) - 31 * 32`; the unipolar numerator omits the offset.
Each side applies its channel gain, divides by 32 with nearest rounding
(ties away from zero), then the PSG sums its channels and halves with truncation
toward zero. This PSG output subsequently enters the separate one-third-per-source
PCM mixer. Oscillator phase still advances normally. The analytical getter
recomputes this mean directly from waveform memory. The clocked ABI-14 DAC
holds each channel's output; a waveform write can immediately publish its
point value before the next positive PSG clock refreshes the mean.

Period zero means 4,096 clocks and does not select the mean. Periods 6 and
above retain instantaneous samples. Noise and DDA bypass the mean, as do
configured LFO source/destination channels and channel 1 held by the LFO
trigger. Other channels remain eligible during modulation. The legacy
register-storage path remains available with synthesis disabled.

**ADPCM.** The existing nibble-consumption events now update an unsigned
12-bit accumulator and adaptive index. The accumulator wraps modulo 4096;
it does not saturate. The raw signed PCM getter is `(accumulator - 2048) * 16`.
Actual pending-play start and soft reset initialize decoder state; stop holds
it. Decoding does not change port timing, length, IRQ or DMA decisions. This
preserves the digital 12-bit value and does not emulate the chip's 10-bit DAC
or analog filter.

**CDDA.** `SectorProvider::read_audio()` returns one sector of 1,176 interleaved
signed samples: 588 left/right frames, 2,352 bytes. CHDv5 AUDIO payloads are
converted explicitly from big-endian words to host numeric values. Disc LBA,
four-frame-padded CHD storage and stored/unstored pregaps remain distinct.
MODE1 data reads continue to reject AUDIO sectors. ISO remains data-only.

`audio_playable()` separately classifies the selected Gear playback profile.
Main audio regions play; stored audio-track pregaps play only when preceded
by another audio track. Data, unstored gaps and nonplayable lead-ins generate
explicit reference-defined silence. An unsupported provider, changed source
or genuine decode error still faults; those failures are never muted to zero.
`CddaPcmCache` retains one sector and invalidates it when the provider or LBA
changes. It does not extend the provider's lifetime.

The output stream uses a separate digital source cursor so all **588 frames
per audio sector** are consumed once, including loop, pause/resume and finite
stop boundaries. Guest seek, command, sector and IRQ timestamps remain owned
by the existing control timeline. Exact alignment with a reference emulator's
resampler or original hardware sample phase is not claimed.

## Diagnostics and verification

TCP status and final runner JSON contain `audio_output`: enable state, rate,
channel count, generated frames, nonzero counts per source and mixed output,
peak, PCM hash, discarded queue frames, WAV frames/truncation and desktop
device/queue/mute telemetry. The hash uses little-endian signed sample bytes,
independent of host byte order. Nonzero energy or a matching hash is evidence
about digital data, not proof someone heard correct sound.

Focused authored tests cover source clocks, signed literals, endian/channel
order, CHD padding/hunk boundaries, gaps, cache identity, decoder vectors,
mixer scheduling and bounded host/capture behavior. The current expanded-module
SDL build passes all **30 suites / 316 Python tests**, including **776 PSG**,
**29,418 timing** and **20,852 mixer** expectations. A clean public-source default
build passes **28 suites**, with eight desktop-only skips among the same 316
discovered Python tests.
The focused checks and separate consumer qualification are in [STATUS.md](STATUS.md).

### Independent digital source checks

Enable the authored probes explicitly; external reference code is not needed
for normal builds or tests:

```sh
cmake -S . -B build-reference -G Ninja -DCMAKE_BUILD_TYPE=Release -DPCE_BUILD_REFERENCE_PROBE=ON
cmake --build build-reference --target pce-pcm-probe pce-adpcm-probe
python scripts/psg_reference.py --gear-source /path/to/Geargrafx/src --miniz /path/to/miniz --probe build-reference/pce-pcm-probe.exe --out .local/new-psg-reference
python scripts/adpcm_pcm_reference.py --exe .deps/geargrafx-1.8.4-oracle/Geargrafx.exe --gear-source /path/to/Geargrafx/src --probe build-reference/pce-adpcm-probe.exe --out .local/new-adpcm-reference
```

Use the executable suffix appropriate to the host. The PSG source adapter
needs a GCC-compatible `g++` (or `--compiler` path) and `miniz.h`. It requires
unmodified Geargrafx 1.8.4 source at commit
`1c62a549328241518101f5be5bf3e6840b96ea5d`, verifies each source hash, and
compiles a separate oracle executable in the new output directory. Its
**3,262 authored cases / 49,258 stereo pairs** exactly match the runtime,
including six waveform indices and two noise seeds per observation. Cases
cover both DAC profiles, waveform periods, fractional means at all gains,
side balance, DDA, noise and LFO. Each observation follows a positive
oscillator-clock advance: this does not qualify Gear's cached DAC output
immediately after a zero-clock register write or CPU bus-access phases.
The previous runtime fails the same mean-sensitive plan; the corrected one
passes. All external source and probe identities are checked again at closeout.

The ADPCM adapter uses the pinned Windows Geargrafx 1.8.4 binary in an isolated
portable configuration under `.deps/`. It reads, but never loads or patches,
the emulator's v44 save states. An exact, unique authored 64 KiB RAM marker,
header/build checks and agreement with public device fields precede access
to serialized predictor, adaptive index and 16.16 clock phase. An ordinary
upstream `src` directory or the flattened research cache supplies the pinned
layout references; executable and source identities are mandatory.

Its **18 cases / 108 main checkpoints** cover all 16 playback rates,
predictor wrap and index clamps, nibble order, address wrap, lengths, IRQ flags and
running phase. Five further continuous stop/restart/reset checkpoints use
one initial probe state, and 131 raw states are checked overall. The held
digital value remains `(predictor - 2048) * 16`; no ADPCM runtime decoder
change was required. A finite-end vector deliberately records distinct
stopped-phase residues: Gear 186,918, runtime 55,846, a difference of two
master ticks. Both values follow independently checked clock rules; the
reference retains its final whole six-tick CPU callback while the runtime
stops at the exact integer tick. This is a narrow documented difference,
not a claim of equal stopped phase or general bus-edge timing.
The owned emulator process stops and temporary configuration is removed;
authored media, probe, binary and reference sources remain unchanged.

Both adapters verify digital source behavior before output filtering,
resampling, source mixing or device presentation. The authored adapters and
wrapper are distributed; GPL emulator implementation files remain external
inputs, never copied into or linked with the toolkit runtime.

### Independent filtered-source and resampler checks

The authored filter probe is optional:

```sh
cmake --build build-reference --target pce-filter-probe
python scripts/filtered_audio_reference.py --gear-source /path/to/complete/Geargrafx --probe build-reference/pce-filter-probe.exe --out .local/new-filter-reference --compiler g++ --library /path/to/libchdr-static.a --library /path/to/libchdr-lzma.a --library /path/to/libminiz.a --library /path/to/libzstd.a
```

The adapter requires the same pinned Geargrafx commit above, a complete
checkout with exact Git-blob bytes, and explicitly supplied static media
dependencies. On Windows, use `core.autocrlf=false` when cloning/checking out
the external reference. It compiles the unchanged emulator core into a private
oracle, separately from the toolkit. Source, compiler, libraries, probes,
authored plans and actual outputs are hash-bound and checked again at closeout.
No external emulator implementation or executable enters the public runtime.

Actual Gear `Sample`/`EndFrame` signed-16 output agrees on **59,505 PSG stereo
frames across 3,266 authored cases** and **34,112 ADPCM stereo frames across
17 held-input cases**. PSG checks include fractional/unclipped sums, stereo
DC decay and the prior waveform/DDA/noise/LFO corpus; drains of 1 and 509 frames
produce identical output. ADPCM inputs use public save/load APIs to replace
only an authored held predictor while retaining actual filter histories,
with reset/decay and fader targets zero/one. All 16 rate-register settings
are present, but these are presentation fixtures without decoder clocking.
ADPCM drains once per sample; its fixture does not establish variable-chunk
invariance, a continuous fader timeline or new decoder-clock parity.
Neither stage comparison establishes an identical retail mixed stream,
bus-access phase, hardware response or device playback.

The FIR is qualified separately by authored mathematical and streaming tests,
not by claiming a Gear core resampler match. The 160-phase response sweep at
50 Hz intervals through 18 kHz has worst magnitude error **0.001661 dB**;
worst per-phase source-Nyquist rejection is **72.27 dB**. Coherent streamed
20.5/21.5/22 kHz input tones put their tested interpolation images
**77.62â€“81.35 dB below input amplitude**. Tests also cover impulses, exact DC
gain, stereo separation, signed rounding/clipping, frame counts, reset,
drain/clock partitions and persistent history. This measures those vectors
and frequency points, not every possible signal or a console analog circuit.

### Clock-driven independent source integration

```sh
cmake --build build-reference --target pce-timed-audio-probe
python scripts/timed_audio_reference.py --gear-source /path/to/complete/Geargrafx --probe build-reference/pce-timed-audio-probe.exe --out .local/new-timed-reference --compiler g++ --library /path/to/libchdr-static.a --library /path/to/libchdr-lzma.a --library /path/to/libminiz.a --library /path/to/libzstd.a
```

The new adapter separately compiles the same pinned, unchanged Gear core and
invokes its real `Audio::Clock` scheduler. Timestamped authored register writes
and RAM loaded through public APIs exercise source clocks, real ADPCM decoding
and filtered PCM together. It does not inject a decoder predictor or filter
history. Source, libraries, compiler, 40 compiled objects, plans and raw outputs
are bound and rechecked.

The executed comparison passes **102 cases / 1,551 checkpoints / 75,137 stereo
frames**: 76 PSG cases (62,670 frames), 22 ordinary ADPCM cases (12,021), one
mixed case (410) and three separately qualified overdue-rate cases (36).
PSG cases include 30 held-DDA write sequences, all six channels, waveform,
noise, LFO, first sample edges and exact rational-period boundaries. ADPCM
cases clock the decoder at all 16 rates, including stop/start, reset, finite
playback and rate changes. PCM equality is measured **after integer one-third
mixer headroom**; this is not an exact pre-mix signed-16 source comparison.
Decoder predictor/index, addresses, length, nibble, control and IRQ flags are
checked separately, with exact running phase.

Whole and irregular callback partitions agree for ordinary vectors. When a
rate change leaves multiple nibbles overdue, Gear consumes at most one nibble
per callback. Those three vectors explicitly compare against its one-master-
tick callbacks, retain the actual coarse-callback disagreement and require
the toolkit's whole/irregular results to agree. The toolkit does not adopt
the reference's callback dependence. Stopped callback-quantized ADPCM phase
is retained diagnostically but excluded from equality.

Calling `Audio::Clock` alone does not advance Gear's core master-time counter.
Fader progression, ADPCM bus-slot/DMA timing and CDDA playback are therefore
outside this oracle; the fader is disabled and no DMA or delayed RAM port
traffic is used. This synthetic integration does not qualify retail mixed
audio, physical output or a console analog circuit.

### ABI-15 sample-latch regression

Two fresh headless TCP runs reproduce the original 93,735-frame assisted
route with legacy raw 44.1 kHz and Gear filtered 48 kHz. Every guest/native
checkpoint and all PCM/WAV results match the preceding corresponding ABI-14
run exactly. No new assists or gameplay progression are introduced. The
new sample-port semantics are qualified separately through authored CPU
sequences and the unchanged Geargrafx core, rather than inferred from this
retail regression. See [current results](STATUS.md#ys-iii-latch-regression-through-tcp).

### ABI-14 source-timing Ys III regression

Fresh headless TCP executions complete the same 93,735-frame assisted route
with legacy/raw/44.1 kHz and gear/filtered/48 kHz settings. Each preserves all
25 guest images/checkpoint states, three final statuses, original device/CPU
diagnostics and the exact native/interpreted work. Legacy preserves all old
PCM fields and the bounded WAV byte for byte. Gear timing retains 69,095,406
source frames and yields 75,205,884 output frames, with raw-source hash
16,552,896,032,681,844,245 and processed hash 12,432,665,724,897,062,919.
The source count is checked against guest master time, and the output count
against the rational resampler, at every checkpoint/final status. Runtime
discard is zero. The first 30 seconds of filtered WAV remain unchanged from
the earlier opening; the whole-stream PCM hash captures later timing changes.

This uses a private, disclosed snapshot of the consumer's TCP helpers adapted
for ABI 14, without modifying that project's active native-coverage work.
Its final wrapper assertion initially counted submitted bytes rather than
changed bytes; a separate read-only closeout rechecks the retained successful
supervisor executions, original 709 transactions / 723 changed bytes and
all provenance, preserving the failure receipts. There is no new assistance,
campaign progress, official consumer-run or new device-playback claim. See
[STATUS.md](STATUS.md#ys-iii-timing-regression-through-tcp) for measurements and
the separate internal-retail versus independently clocked synthetic scopes.

### Retained ABI-13 raw and filtered Ys III TCP qualification

Fresh headless and rebuilt packaged-desktop executions each complete the same
**93,735-frame** assisted route in raw 44.1 kHz and filtered 48 kHz modes.
All 25 guest image hashes, checkpoint states, original guest diagnostics,
709 original RAM transactions / 723 changed bytes and final execution counts
remain exact: 2,920,491,782 native and 981 interpreted retirements, 981 guard
misses, and all 460,685 block transfers native. No additional assistance or
campaign progress is introduced. Raw mode also preserves every original PCM
counter/hash and the byte-identical 30-second WAV.

Filtered 48 kHz mode produces **75,205,884 frames**, exactly
`floor(69,095,406*160/147)`, with PCM hash **8,515,195,911,678,413,936**, peak
13,355 and zero runtime discard. Its raw-source projection retains all three
source activity counters, raw mixed activity 65,958,163, peak 13,000 and hash
7,177,686,580,420,813,080. The processed stream agrees between headless and
desktop hosts. Their bounded 1,440,000-frame 48 kHz WAVs are byte-identical,
SHA256 `daac69ca4a6707ac94fe4fc5f6006c362a3918835ef52b909e6183c7e8d7770d`.
This demonstrates processed reproducibility and raw preservation; it is not
an independent Geargrafx retail mixed-audio comparison or a listening test.
Both full-route desktop runs explicitly mute unthrottled device playback.

Separate paced packaged runs accept **710,526 output frames at 44.1 kHz** and
**773,361 at 48 kHz**, from the same 710,526 source frames. Timestamped pause
snapshots retain guest, raw-source and processed-output diagnostics; resume advances
normally. Queried device rates match the selected rates, with stereo SDL float
format 33056; these API queries do not measure analog output. Both start from
an empty working directory without SDK or packaged `bin` paths, and verify the
actual loaded adjacent SDL DLL before and after execution. Runtime discard is
zero; explicit pause flushes drop 2,393/2,782 device frames, with peak pending
queues 1,364/1,675 and final queues zero. These opening checks contain CDDA
energy, not active PSG/ADPCM energy, so their scope is device acceptance and
pause/input/capture behavior rather than source-filter quality. No RAM edits
are used in the paced probes. All owned test processes exit cleanly.

### Retained ultrasonic-profile Ys III regression

A fresh headless TCP replay of the same assisted **93,735-frame** route
matches all 25 guest image hashes, 25 checkpoint states, every original final
guest diagnostic and the original native/interpreted counts. Source and input
identities remain stable before and after execution; the owned child stops.
It uses the same 709 RAM transactions / 723 changed bytes, IPL entry, volatile
BRAM and explicit `gear-good` unknown-command response profile. No additional
assistance or campaign progression is introduced.

All source/mixed audio counters remain exact against the earlier profile:
**69,095,406 stereo frames**, nonzero PSG 27,644,755, ADPCM 4,030,681, CDDA
49,762,727 and mixed 65,958,163; peak 13,000, PCM hash
**7,177,686,580,420,813,080**, zero runtime queue discard. The first 1,323,000
WAV frames retain SHA256
`ee86382ebc96da7833c3b6fe36dd6b8c7703cc9a8f85d00e3f1d6d25b123d40f`.
The waveform-mean correction is exercised by authored ultrasonic vectors;
this retail route establishes regression compatibility, with no observed
PCM change or audible-improvement claim. Neither route reproducibility nor
the source oracles qualify mixed output against hardware.

The rebuilt packaged Ys III desktop consumer independently matches the
same complete route and digital output. Its separate paced TCP probe submits
**710,526 frames** to the default device, with fast-forward mute false,
zero runtime discard, **2,680 pause-flush drops**, peak queue **1,583** and
final queue zero. Timestamped paused snapshots at least 0.15 seconds apart
retain guest/PCM state; resume advances normally. Both runs verify the live
adjacent SDL DLL's identity without SDK or packaged `bin` on the child PATH,
from an empty working directory. The full replay intentionally mutes
fast-forward device output. All **116 consumer tests** and **137 independent
evidence checks** pass; the latter rehashes 487 actual artifacts. This is
packaged stream acceptance/consumption and regression evidence, not listening,
analog loopback or independent mixed-PCM parity. Owned test children stop.

### Retained CDDA and presentation checks

The separate live Geargrafx 1.8.4 CDDA adapter is:

```sh
python scripts/pcm_reference.py --exe .deps/geargrafx-oracle/Geargrafx.exe --probe build/pce-pcm-probe.exe --out .local/new-pcm-reference
```

It creates authored BIOS/BIN/CUE data and owns an isolated portable emulator
configuration, save directory and child process. The verified run matches
**56 raw CDDA stereo pairs / 112 scalar samples**: 40 audio pairs and 16
data-track silent pairs. Comparison uses Gear's observed LBA and the preceding
generated sample index with the fader disabled; it does not assume aligned seek/sample phases.
Another **24 settled PSG waveform-index checks** match at frequencies 64,
127 and 512, with checkpoints safely between bus-access/oscillator edges.
All authored inputs remain unchanged and the owned child/configuration stop
and clean up. Gear's MCP exposes no raw PSG/ADPCM decoder samples; the separate
source/save-state adapters above establish their stated digital scopes.

The paced SDL device check separately submits **930,219 stereo frames** over
approximately 21 guest-clock-paced seconds. The device opens, fast-forward
mute is false, the input queue returns to zero, and pause flushing accounts
for 1,032 dropped presentation frames. Peak pending input is 1,591 frames;
the runtime source queue discards none. This establishes device-stream
acceptance/consumption, not a listening or analog loopback result. The test's
owned process exits cleanly. See [STATUS.md](STATUS.md) for final batch scope.

The earlier retained 93,735-frame assisted Ys III TCP route passes
with audio enabled: all 25 guest images and every original final guest JSON
value remain exact against the previous full-native run. It generates
69,095,406 PCM frames with PSG, ADPCM and CDDA activity, peak 13,000 and zero
runtime queue discard. Its WAV retains the bounded first 1,323,000 frames
(5,292,044 bytes), with truncation explicitly reported. Device output is
intentionally muted during this unthrottled run; its source measurements are
separate from the paced device-stream result and independent Gear sample oracle.
It adds no new assistance, progression or campaign-completion claim. Its
PCM hash and WAV describe the earlier instantaneous PSG profile; the fresh
corrected-profile regression above independently reproduces their values.

The adapter uses CUE for the independent sample comparison. The CHD provider
tests use an authored decoder ABI double to isolate byte order and geometry;
that double is not a compression decoder. Analog filtering, full-band antialiasing,
reference resampling, physical output correctness and complete retail sound
remain separate qualification work.

## Primary sources and licenses

- [Geargrafx 1.8.4 CDDA samples](https://github.com/drhelius/Geargrafx/blob/1.8.4/src/cdrom_audio_inline.h),
  [CHD sample order/mapping](https://github.com/drhelius/Geargrafx/blob/1.8.4/src/cdrom_chd_image.cpp)
  [playable-region rules](https://github.com/drhelius/Geargrafx/blob/1.8.4/src/cdrom_image.cpp)
  and [PSG digital profile](https://github.com/drhelius/Geargrafx/blob/1.8.4/src/huc6280_psg_inline.h):
  GPLv3, used as an external oracle and behavioral reference; no implementation
  code is copied into this toolkit.
- [Pinned Geargrafx PSG source](https://github.com/drhelius/Geargrafx/blob/1c62a549328241518101f5be5bf3e6840b96ea5d/src/huc6280_psg_inline.h)
  and [ADPCM decoder/state serialization](https://github.com/drhelius/Geargrafx/blob/1c62a549328241518101f5be5bf3e6840b96ea5d/src/adpcm.cpp):
  GPLv3 external oracle and layout references for the new authored adapters.
- [Geargrafx PSG output filter](https://github.com/drhelius/Geargrafx/blob/1c62a549328241518101f5be5bf3e6840b96ea5d/src/huc6280_psg.cpp)
  and [ADPCM presentation filter](https://github.com/drhelius/Geargrafx/blob/1c62a549328241518101f5be5bf3e6840b96ea5d/src/adpcm_inline.h):
  external GPLv3 behavioral references for the separately compiled filter oracle.
- [Geargrafx source/sample scheduler](https://github.com/drhelius/Geargrafx/blob/1c62a549328241518101f5be5bf3e6840b96ea5d/src/audio_inline.h):
  primary source for ceiling-rational observations and the source-clock ordering
  exercised by the independent timed oracle.
- [SDL3 stream formats](https://wiki.libsdl.org/SDL3/SDL_GetAudioStreamFormat)
  and [stream conversion](https://wiki.libsdl.org/SDL3/SDL_GetAudioStreamData):
  input/device conversion is distinct from toolkit PCM/WAV generation.
- [libchdr](https://github.com/rtissera/libchdr): BSD-3-Clause primary CHD format/
  decoder source. It remains an explicitly selected optional dependency.
- [OKI MSM5205 datasheet, pages 3â€“4](https://elektronikjk.pl/elementy_czynne/IC/MSM5205.pdf):
  the original decoder/DAC and wrap behavior, hosted by a document mirror.
- [SDL3 audio streams](https://wiki.libsdl.org/SDL3/SDL_OpenAudioDeviceStream):
  API documentation for the optional zlib-licensed SDL playback dependency.

These references establish provenance and scoped expectations; they do not
turn the digital profile into hardware qualification.
