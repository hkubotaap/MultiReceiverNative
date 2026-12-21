# RF backend per-batch processing (package 9)

Current update (2026-12-16): weak/dual demodulation and two-SDR diversity now run in
the native planner/backend. See [RF_MULTIPATH.md](RF_MULTIPATH.md) for operation and
validation. Earlier migration notes below describe the coverage at their own dates.

Added to the migration scope by the user on 2026-12-04. The RF backend
(`app/std_t98_30ch_multi_rf_backend.py`) was the process with the most CPU: 49% of a core.

## Where the time goes (live, band 351, RTL-SDR, before step 1)

The backend runs under GNU Radio's scheduler. The radio (sdrio.dll), the front end (rotator,
resampler, DC correction, PFB channelizer) and the channel bank DSP (chanbank.dll) are already C;
the blocks around them are Python.

| Part | Kind | Per minute (stall probe, wall time) |
|---|---|---|
| Front end (`rf.frontend`) | C | 3.4 s |
| Channel bank DSP (`rf.dsp`), caller's share | C | 3.2 s (+ ~13% of a core on 3 worker threads) |
| Sync-word correlator (`rf.sync`) | Python | ~3 s (all-channel scan 1.1 s, frame handling 1.0-1.6 s) |
| Input level meter | Python block | 1.3 s (14,000 calls) |
| Spectrum tap | Python block | 0.9 s |
| Frequency-error monitor | Python block | 0.7 s |

Per thread (30 s): the front-end thread (front end + channel bank + correlator) 16.6%, the three
chanbank workers 4.1-4.5% each, the other GNU Radio block threads 1-5% each; about 41% in all.

The stall probe measures wall time. Under GNU Radio, Python blocks wait for the GIL held by the
other Python blocks, so a Python part's wall time is not its CPU time; compare per-thread CPU.

## Step 1: sync-word scan windows in C (38ca953)

`app/core/rf/chanbank/sync_scan.c` (in chanbank.dll): `ss_scan_rows` is the correlator's
all-channel SSE pass, `ss_scan_channel` the per-channel window step. The values are bit-identical
to the NumPy code:

- NumPy's pairwise float32 row sum (8 accumulators; np.sum adds it to the identity 0);
- np.minimum propagates NaN; the all-channel pass takes np.nanmin, the per-channel pass np.min;
- thresholds (a Python float or the float32 per-channel array) compare in float32, as NumPy 2
  promotes them; the gain multiply is float32;
- `#pragma fp_contract(off)`: no FMA.

The NumPy code stays: `native_scan = False` runs it (the tests' reference), and correlation mode
always uses it. A chanbank.dll without `ss_scan_rows` keeps the NumPy scan.

Checks: 4,000 random kernel cases (NaN, infinities, values at the threshold, 1e-20..1e19) equal on
NumPy 2.2.3 (bundled) and 2.4.3; `tests/test_sync_scan_native.py` runs whole correlators side by
side (C, NumPy vectorized, NumPy per channel) with flywheel probes, strong-channel float32
thresholds, uneven inputs and NaN symbols: identical frames and state.

Speed: correlator work() per 120-symbol batch, 30 channels 0.57 -> 0.35 ms, 97 channels
1.49 -> 0.78 ms. Live, the effect is within the noise: front-end thread 16.6 -> 15.8%, process
~41 -> ~39%; the stall probe's `rf.scan_all` wall time stayed at ~1.1 s/min (GIL waits; ctypes
releases the GIL on each call). The scan kernel was not where the correlator's time went.

## Step 2: input level meter in C, inside the front end (038b099)

With the C front end the level meter is no GNU Radio block any more: `FrontEndBlock._run` hands
`_InputLevelMeter.measure` each chunk it takes (every radio sample once), and chanbank.dll's
`lm_measure` (level_meter.c) measures `samples[::16]` of the chunk. Without the C front end (the
GNU Radio chain) the meter stays a block, and without `lm_measure` it measures with NumPy.

Deliberate difference: the clip count and the sample count equal the NumPy meter's for the same
chunk; the power is `re*re + im*im` in double where NumPy squared a float32 hypot (CPU-dependent
SIMD rounding), so the two differ by float32 rounding (tested to 1e-6 relative). The meter only
feeds dB gain decisions, and under GNU Radio its chunk boundaries were never deterministic anyway.

Live (after the start-up searches settled): the meter's 14,000 Python calls a minute and its
~4.6% thread are gone; process ~41 -> ~36% of a core (front-end thread 16.0%, chanbank workers
4.2-4.4% each, the rest 3.0% and below). Gain control still runs on the readings (gain log
06:55: `quiet 31->33dB rms=-36.0dBFS`). Right after a restart every active channel starts a call-head
search (`rf.lookback` 5 s in the first minute), so measure a minute or two later.

Tests: `tests/test_gain_fast_clip.py` (C against NumPy over 240 chunks of 0..200,000 samples with
clip-edge values; the front end measuring exactly the chunks it runs). The GNU Radio backend tests
run under the bundled Python with pytest appended to sys.path; their only failures
(`test_live_band_switch`, chain_count 126 vs 97) fail the same before the change.

## Step 3: the scan without per-channel glue, AVX2 windows (ee9bf44)

A profile showed step 1's time going to its Python glue (an address and a contiguity check per
channel per call, ~110 ctypes objects a call), not to the kernel. Now ChannelBankSink hands the
correlator the channel bank's output matrix (`symbol_matrix`) for the batch, so the C scan takes
the rows by base address and stride; the per-call arrays and their addresses are reused; the quiet
channels' bookkeeping is one loop over `.tolist()` values (the `_update_metric_stats` rules inlined).
The window metrics run eight windows per AVX2 vector with the scalar float32 operations in the same
order (lane arithmetic is exact): still bit-identical, now also checked with inputs of 60-9,000
symbols (the 64-window block boundary and the large-input path) on both NumPy versions.

Correlator work() per 120-symbol batch: 30 channels NumPy 0.55, C 0.21 ms; 97 channels 1.16 ->
0.38 ms. Live: `rf.scan_all` 1.14 -> 0.19 s a minute. Per-thread CPU did not move visibly (front-end
thread 16.0-16.6%, process ~36%): the remaining correlator time is frame handling (`rf.frame`
1.2-1.9 s a minute, of it the call-head search 0.7-1.1 s).

## Step 4: spectrum and frequency error called by the front end (29777ed)

With the C front end the spectrum tap and the frequency-error monitor are no GNU Radio blocks:
`FrontEndBlock.taps` holds them and the front end calls their unchanged `work()` with each corrected
batch it produces. Two block threads and their gateway calls go; port 0 keeps a C++ null sink (the
DQPSK branches may still read it as blocks). A tap that raises is reported once and dropped, so
reception goes on; the taps stop with the front end. `tests/test_frontend_taps.py`.

## Step 5: the ghost check's spur relation as a table

`_spur_related(strong, weak)` (whether a channel sits on a stronger one's spur or mirror) depends
only on the pair and the ghost plan; it was computed with NumPy per pair, ~220,000 small calls per
30 s in `_transmitters`. It is now one table per plan (same float operations, vectorized; the
per-pair code stays as `_spur_related_reference` and the test compares every pair on random plans,
and `_transmitters` against the old loop).

## Replay benchmark (same capture, same process path)

`rf_replay_bench.py` (scratch tool) builds the backend like `main()` from a capture's recorded
arguments plus `--replay`, without starting the GNU Radio scheduler, and feeds the capture to the
front end in 0.05 s pieces: front end, channel bank, correlator, spectrum and frequency error run
in one thread (before step 4 the harness calls the two taps itself). 30 s of
`20261201_221814_trig_uc0_351.2563MHz.cf32` (126 chains):

| Version | Frames (digest) | Front-end thread wall | Process CPU |
|---|---|---|---|
| b220927 (before package 9) | 773 (940c9687395cfd91) | 3.82-3.84 s | 25-26% |
| 29777ed (steps 1-4) | 773 (940c9687395cfd91) | 3.27-3.33 s | 23-27% |
| step 5 | 773 (940c9687395cfd91) | 3.09-3.13 s | ~24% |

Identical frames from the same signal across all versions. The process CPU is dominated by the
channel bank's C workers and varies by +-1.5 points run to run; the GNU Radio and GIL overhead the
live receiver also saved (steps 2 and 4) is not in this harness. Profile of the front-end thread
now: channel bank DSP (C) ~47%, front end (C) ~12%, correlator ~35% (frame handling and the
call-head search; the per-batch scan is ~2%).

## Step 6: the channel bank DSP, 42% less CPU, bit-identical (9e2a57e)

Stage times on the capture (single thread, 30 s of signal, a timer build): FM demodulation + DC
blocker 2.26 s (angle 0.76, moving averages 1.09), x10 resampler 1.78 s, FFT filter 0.78 s, symbol
sync 0.25 s, squelch and powers 0.06 s. Changed, each a rearrangement of the same float operations:

- DC blocker: the four moving averages and the delay line keep their state in locals with one
  shared position (they advance together from the reset; otherwise the old per-sample code runs),
  so the rings no longer alias the state through the channel struct; 1/8192 is a multiply (a power
  of two: the same correctly rounded value as the division, subnormals included).
- Quadrature demodulator: GNU Radio's fast_atan2f eight pairs at a time in AVX2, every branch a
  blend (ordered compares are false for NaN in both), the double `z < TAN_MAP_RES` reproduced in
  float, the table read by gathers. Alone: 13.1 -> 1.25 ns a pair.
- Resampler: eight consecutive inputs per vector instead of the ten phases (8 + 2 lanes), real and
  imaginary parts stored apart; each output still sums k = 0, 1, ... in order, multiply then add.
  `#pragma fp_contract(off)` for the file.

Checks: old and new DLL loaded side by side on random inputs (squelch on/off, channels enabled and
disabled, calls of 1-2,000 samples, lookback ring): 350,000 symbols, the rings, powers and backlogs
bit for bit; `tests/test_chanbank_exact.py` pins the original code's digest for a fixed input built
from integer arithmetic and `math` only (the same on NumPy 2.2 and 2.4, GNU Radio or not) and
compares the AVX2 angle with the scalar one on 25,000 pairs incl. NaN, infinities and the threshold.

Replay, single-thread channel bank: 7.16 -> 4.12 s CPU per 30 s of signal, the same 773 frames
(digest 940c9687395cfd91). With 4 threads the unpaced replay runs ~12x real time and the
correlator's per-second search limits (LOOKBACK_MAX_PER_SECOND, BACKFILL_MAX_PER_SECOND, wall
clock) then pick differently, so frames differ from run to run; paced to 4x real time (`PACE=4`)
old and new give the same digest again. Compare frames only paced or single-threaded. Live after the change: process 29.3% (was ~35%),
the three chanbank workers 4.5 -> 2.8% each, `rf.dsp` 3.2 -> 1.9 s a minute. CPU seconds
of paced runs are not comparable either (the CPU clocks down under light load).

## Step 7: the C front end, 6.6% -> 2.5% of a core, bit-identical (168cc72)

The captures are recorded after the first resampler (800 kS/s), so the replay skips it; the front
end was measured alone with the live geometry instead (`fe_bench.py`, scratch: 2 MS/s synthetic
input, x2/5 with GNU Radio's 166 resampler taps, 128-bin channelizer with 1861 taps, 97 outputs):
resampler 0.85 s, channelizer 0.23 s, DC correction 0.04 s per 20 s of input.

- Resampler: outputs i, i + group, ... (group = I / gcd) have the same phase and read inputs
  stride_in = D / gcd apart (x2/5: every second output, five inputs apart). With the chunk split by
  input index mod stride_in, eight such outputs read consecutive floats: one AVX2 vector, each lane
  summing k = 0, 1, ... in order, multiply then add; the remaining outputs one by one as before.
  (A chunk too large for out_cap now returns -1 before touching the state.)
- Channelizer: eight bins per vector, each bin still summing its arms in order; the interleaved
  samples are split into real and imaginary parts with shuffles.

20 s of input: 1.31 -> 0.50 s CPU; the digest of every output (resampled, corrected, channelizer
grid) equals the old DLL's. `tests/test_chanbank_exact.py` pins the front end's original digest
(chunks of 1 to 100,000 samples) and computes both digests in a fresh interpreter: once GNU Radio
has made FFT blocks in a process, FFTW has its wisdom and may plan the FFTs another way (other
rounding, for the old code as for the new), which made the pinned digests fail after GNU Radio
tests in the same pytest run.

Live after the change: process 25.9% of a core (was ~29%), `rf.frontend` 3.4 -> 1.1 s a minute.

## Step 8: the call-head search's RICH check from eight values (950f987)

The search sorts the sync-word candidates by fit and checks each one's RICH (sync burst: F=0 and
parity) until one decodes; each check quantized, dewhitened and turned all 192 symbols into a bit
string (~150 us). RICH is symbols 10..17 and its dewhitened bit is just the sign of each value
(NaN quantizes to 0: bit 0), so `_rich_says_sync_burst` decides from those eight values and only a
passing candidate takes the full path, which is unchanged. `tests/test_lookback_rich_check.py`
compares it with the full decode on all 4^8 RICH patterns, NaN in each place and 20,000 frames.
`quantize_float_symbols` and `symbols_to_binary_string` (shared with the protocol service) do the
same work with fewer NumPy passes and a lookup table (`tests/test_frame_layout_fast.py` compares
them with the original forms, edges, NaN and every input type).

Real capture: same frames; one search ~16 -> 9 ms, the search's share of the correlator 0.71 ->
0.48 s per 30 s (profiled). Full pytest: the same failure set, 2000 passed. Live: `rf.lb_find` 7-9 ms a search (was 15-20 ms);
the process measured 28.2% in a busier minute (the unchanged chanbank workers 2.1 -> 3.1% each).

## Step 9: the front end reads the radio's ring itself (7790109, ab219ba)

Live with GNU Radio and the C front end, `FrontEndBlock(radio=RingSource)` has no input: each call
reads up to a batch (0.05 s) from the sdrio ring, as much as its output has room for, and runs the
front end, bank and taps. The ring's reader (RingSource, ~14,000 Python gateway calls a minute and
a thread) is no longer a block. Failure handling (-1 with the reason when the radio stops) and the
stall-probe notes are RingSource.work's; the radio starts and stops with the block. Replay, remote IQ
and the native runtime keep the reader block. The front end is chunk-invariant, so the samples are
the same: `test_the_c_front_end_reads_the_radio_itself` pushes 600,000 samples into the silent test
device and gets the front end's own output bit for bit.

The first version timed the whole call as `chanbank`, wait for the radio included: the processing
monitor read ~57 s of chanbank a minute. The wait is outside the timed part now (ab219ba).

Measured like for like (`radio_ab.py`, scratch: GNU Radio graph, silent test device fed at 2 MS/s
in real time for 20 s, front end only): reader block + front end 4.8-6.6% of a core, front end
reading the radio 4.1-4.5%. Live the process measured 33% in its first minutes, in heavy traffic
(the unchanged chanbank workers at 3.8% each, the call-head search 3.3 s a minute). After the timing
fix: chanbank 7.4-7.8 s a minute again, RF processing keeping up 99.8%, SDR overflows 0.

## Next

The correlator's remaining Python (frame collection, refine/ghost/flywheel/backfill, per-channel
bookkeeping) and the Python blocks (level meter, spectrum, frequency error, the radio read) cost
mostly per-call interpreter time and GIL hand-offs, so the step that pays is fewer Python calls:
the level meter folded into the C front end's input pass, and the correlator's per-batch loop as
one C call with Python only for the rare events (a frame finished).

Test note: py -3.12 has no FFTW, so chanbank tests skip there; run them with the bundled
`python\Library\bin` added by `os.add_dll_directory` before pytest starts.

## Python removal: the correlator in C, step 1 (rf_correlator.c)

The goal changed on 2026-12-04 from CPU to removing Python (MIGRATION_REMAINING_PLAN.md). The RF backend's
Python is mostly the correlator and its helpers; the per-batch DSP is C already. The order:

1. the correlator's per-frame rules in C (`rf_correlator.c` in chanbank.dll), compared with SyncWordCorrelator
   on IQ captures: step 1 = scans, frame collection, missed slots, flywheel probe, ghost check, relaxed
   thresholds of strong channels, frame times, FramePacket bytes, debug texts, band-switch reset;
   next the frame re-extraction (fr_refine), the backfill and the call-head search (sl_candidates,
   BurstCombiner, the PICH decodes of protocol_core);
2. the correlator in C live (in the Python backend, with an in-process shadow check as for the protocol service);
3. the rest as a program: sdrio + front end + channel bank + correlator threads, the level/spectrum/frequency
   error/eye monitors, auto gain, the control socket and the status texts, band switching;
4. the supervisor starts it. Two-SDR diversity, 両方式, replay and remote IQ stay with the Python backend until
   ported.

`SyncWordCorrelator(clock=...)` (b486132) makes a replay deterministic: with the sample count as the clock the
frames, times included, do not depend on the replay's speed. `tools/rf_replay_compare.py` replays a capture
through the C front end and channel bank and prints digests of every frame packet and status text;
`--native-correlator` swaps in `core/rf/native_correlator.py`. With STD_T98_SYNC_LOOKBACK=0 (what step 1
covers) the two agree on every byte:

| Capture | Signal | Frames (flywheel / inverted) | Status texts | Ghost drops |
|---|---|---|---|---|
| 20261201_221616_trig_uc0 | 30 s | 553 (127 / 41) | 80 | 13 |
| 20261201_221814_trig_uc0 | 30 s | 774 (270 / 72) | 106 | 6 |
| 20261118_130058 | 60 s | 1,898 (629 / 424) | 273 | 219 |

tests/test_rf_correlator.py runs two of them (skipped without the captures).

Step 2 (frame re-extraction): `rc_set_bank` gives the C correlator the channel bank's handle, and it reads
frames back from the matched-filter ring as frame_refine.make_source does (cb_pending, cb_lookback, fr_refine),
for detected frames and flywheel slots, sending a FRAME_FLAG_DUAL packet when the re-extraction decides a
symbol differently. Compared with STD_T98_BACKFILL=0 and `--without-search`: 20261201_221814 30 s 774 frames
(494 dual) and 20261118_130058 60 s 1,898 frames (1,385 dual), every packet and status text the same.

Step 3 (backfill): a transmission's first detected frame reads its earlier slots back through the same
re-extraction (_backfill_frames / _send_backfill), with traffic_identity and delivered on protocol_core.c's
decoders (pc_frame_float, pc_rich, pc_sacch; protocol_core.c is now also built into chanbank.dll), the sent
candidates kept per channel, the per-second limit and the missed-slot counts. Compared with `--without-search`
on six captures (20261201_221616/221724/221814 30 s each, 20261117_104114/104449 9.6 s each, 20261118_130058
60 s): 4,794 frames, 21 of them read back, every packet and status text the same.

Step 4 (call-head search): rf_lookback.c has find_sync_burst (on sl_candidates, with the voice-extrapolated
slot and what BurstCombiner gets of the diagnostics), decode_sync_burst, BurstCombiner, csm_agreement /
_beats_neighbours and synth_sync_burst, on protocol_core.c (new: pc_encode_tch, pc_list_csm,
pc_dewhiten_levels); rf_correlator.c has _maybe_lookback and _detected_sync_burst. The C correlator now does
everything the live one does (only the opt-in diagnostics files are not carried over), and the eight captures
at hand (5,533 frames: 3,816 dual, 2,347 flywheel, 756 inverted, 38 backfill, 13 call-head bursts) give the same
bytes from both. tests/test_rf_lookback_native.py compares the search function by function on 40 synthetic
rings (found, diagnostics for the combiner, none), the combiner over 120-step sequences of noisy fleet bursts,
and synth_sync_burst; it found a fit limit computed from a wrong sync-word energy (66 instead of 74) that no
capture had reached.

Live (2026-12-04): `STD_T98_RF_SHADOW=1` (CorrelatorShadow) ran the C correlator beside the live one on one
frozen clock per batch: 10 minutes, 11,897 batches, 14,956 frames, 2,038 status texts, no difference. The
receiver then ran on the C correlator (`NativeCorrelator(live=True)`: the Python object keeps the
last_detect_at / sync_detect_count / symbols_seen the monitors read), backend ~20% CPU instead of ~23-28%,
voice delivery unchanged; it is the default since (`STD_T98_RF_NATIVE_CORRELATOR=0` keeps the Python one,
%TEMP%/std-t98-rf-native.log says which runs). Not covered: 両方式 (dual demod), the lookback diagnostics
files. Next: the rest of the backend as a program (sdrio, front end, channel bank and correlator threads, the
level/spectrum/frequency-error/eye/DQPSK monitors, auto gain, the control socket, status, band switching).

## Python removal: the RF program, step 1 (rf_backend.exe on an IQ capture)

The backend's own work per batch is C already (front end, channel bank, correlator); Python builds it from the
configuration and runs the monitors, the auto gain, the control socket and band switching around it. The program
takes the first part over first: `test3.pipeline_plan()` gives the front end's, the channel bank's and the
correlator's construction arguments (taps included) and settings as JSON (`tools/rf_replay_compare.py
--write-plan`; ChannelDsp and FrontEnd keep their arguments as `.plan`). `core/rf/chanbank/rf_backend_main.c`
(+ mini_json.c, built by build_chanbank.bat with the same sources as chanbank.dll) reads the plan, builds
fe_create / cb_create / rc_create from it and runs an IQ capture through them in the backend's batches:
20261118_130058 (60 s) gives the Python backend's 1,909 frames and 273 status texts, every byte, with
`--sample-clock`. tests/test_rf_backend_program.py checks two captures.

Order from here: the radio (sdrio) and the frame / status sockets, so the program can receive live with a plan
the Python backend writes; then the monitors (level, spectrum, frequency error, eye, DQPSK scan, unknown
signals), auto gain and fast clip, the control socket, band switching and IQ capture; then the configuration
(profiles, bands, filter design) in C so the plan needs no Python.

Step 2 (radio and sockets): the plan's "sdr" block says how open_source opens the radio (driver, serial / index,
USB buffers, rate, bandwidth, tuned frequency with the LO offset, correction, bias tee, AGC and gain, HackRF
stages); rf_radio.c loads sdrio.dll at run time and does the same, and `--radio` reads it as
FrontEndBlock._radio_work does (a batch with a 200 ms timeout; the program ends with the device's reason when
it fails). Frames go to the frame endpoint as the Python backend's push server, status texts to
`--status-socket` (source 5), both through native_ui/src/ipc_tcp.c, now shared with protocol_service.exe.
Tested: the same frame bytes over the socket as to the file, status packets arrive, and the synthetic test
device streams. Not live yet: the program still lacks the monitors, auto gain and the control socket.

Step 3 (gain control): rf_gain.c has the auto gain's decisions (AutoGainController with FastRestore, the call
hold and the ceiling; CallActivity), compared with core/rf/auto_gain.py on random sequences. rf_gain_loop.c
runs them as the backend does: the input level meter on every chunk read, run_auto_gain's 1 s loop
(snapshot, call activity from the correlator's sync counts, AGC following, the step, _set_gain with the tuner's
read-back, _apply_squelch on the channel bank, the gain log, the gain_state text on a status connection of its
own) and run_fast_clip's 0.1 s loop. py_float.c writes the floats as json.dumps does (repr, round), checked on
11,000 values. The plan has a "gain" block. On the synthetic test device the program steps the gain down
4 dB a second on its hot input, the squelch following, every text as Python writes it. HackRF's three stages
(rf_gain.c hg_*: HackRFAutoGainController with the AMP hysteresis and FastRestore, compared with hackrf_gain.py on
random sequences in test_rf_gain_native.py; the stage writes with reductions first and AMP off first / on last,
the hackrf_gain status text, MSG_HACKRF_GAIN on the control socket) and the plan's "hackrf" blocks (rfplan,
compared with the Python plan in test_rfplan_plan.py) are in the program; not yet run on a real HackRF.

Step 4 (monitors): rf_monitors.c runs what the backend's taps do on the corrected stream after every batch: the
GUI spectrum (Welch over up to 8 Blackman-windowed 4096-point FFTs, float16 bins in base64, the squelch, the
samples processed, the time and the SDR overflows), the unknown-signal marks from it (channel powers, the noise
floor and neighbour rule, the on/off hysteresis, published on change or every second) and the frequency error
(2^18-sample ring, per-channel offsets of the busiest calling channels every second, per-channel medians,
the summary every 5 s, the automatic correction retuning the radio). The FFTs are FFTW's (NumPy's in Python):
test_rf_monitors_native.py finds the spectrum within 0.01 dB (over 99% of the float16 bins identical), the
offsets within 0.05 Hz, the channel powers within 1e-9 dB, and the unknown-signal texts byte for byte; the
program publishes them on --status-socket (a connection of their own). The plan has a "monitors" block.

Also: the C programs read time.monotonic as the receiver's Python 3.12 does (GetTickCount64, not QPC), since
frame and status times are compared between processes.

Step 5 (control, eye pattern, band switch, IQ capture) and the first live run: rf_control.c takes the
supervisor's commands (squelch, gain mode, auto gain options, call channels, eye channels, IQ correction,
automatic frequency correction; band switch and IQ capture carried out by the pipeline thread between
batches), rf_eye.c draws the eye pattern with eye_native/eye.c. `STD_T98_RF_PROGRAM=1` makes the Python
backend build the receiver, write the plan, free the radio and the frame port and run rf_backend.exe in its
place (`_program_eligible` lists what it does not cover yet: 両方式, 2台受信, DQPSK branches, replay,
remote IQ, --weak-demod). Live on 2026-12-04 (band 351, RTL-SDR): frames, voice delivery (deliver_max
80 ms, none late), SACCH reads and status as before; rf_backend.exe 15.9% of a core and 136 MB against the
Python backend's ~20-28%. Open: the audio health log still counts the Python wrapper as "backend"; the configuration (profiles, bands, filter design) in C so no Python builds the plan.

Step 6 (no resident Python on the RF side): `--write-plan` makes the Python backend build the receiver, write
the plan, close the radio and the frame port and exit (3 = the program does not cover it); the supervisor holds
the backend as `DeferredBackend` (core/pipeline/stack_supervisor.py), a Popen look-alike its poll loop drives:
the planner first, then rf_backend.exe directly under the supervisor with `--delete-plan`, or the Python backend
as before for exit 3 / a missing program / the excluded flags (DQPSK, 2台受信, replay, remote IQ, 両方式,
--weak-demod). The pid file and the health log then measure the program itself. Live 2026-12-04: no Python
process for the RF side while receiving (154 MB less), rf_backend.exe 156 MB, nothing late.
Python left while receiving: key_tool 313 MB, the controller 106 MB, the audio service 111 MB, the secret
service 54 MB, the launcher 12 MB. Python still runs briefly at each start for the plan: removing it needs the
configuration (TOML profiles, bands, filter design) in C, the bit-exactness of the filter designs against
NumPy/GNU Radio's being the part to watch.

## DQPSK / RTCM3 data in the program (2026-12-05)

`--dqpsk-rtcm` with fixed target frequencies no longer sends the receiver back to the Python backend: the planner
(`dqpsk_receiver.plan`, run by `std_t98_30ch_multi_rf_backend` for `--write-plan`) puts a `"dqpsk"` block in the plan
(the filter taps, the session folder and its metadata) and builds nothing; `rf_dqpsk.c` makes the branches from it.
The all-channel scan (`--dqpsk-scan`) is in the program too (below).

Per target frequency, on the corrected stream: `sd_xl` (frequency-translating FIR, decimation) and `sd_rs`
(rational resampler to 38.4 kHz) on the pipeline thread, then a bounded queue (24 chunks; a full queue skips a chunk
and the next accepted one records the gap) to an analysis thread: `dqpsk_core.c`'s burst gate and demodulator
(`dqr_*`: bit-identical to `BurstReceiver` / `demodulate` / `decode_bits`, see `T61_STATUS.md`) and the session recorder
(`channel.cf32`, `analysis.jsonl`, `validated.rtcm3`, `metadata.json`, the same keys as `SessionRecorder`; the RTCM3
fields are `dqpsk_fields.decode_packet` in C). The state is published as `{"dqpsk": snapshot}` (source RF) on a
status connection of the branch's own once a second and at each burst's edges. A band switch pauses the branches
(`dqb_retune`); the skipped samples are recorded as a gap when analysis resumes.

`--stop-file PATH` (the supervisor passes its `--rf-stop-file` marker) ends the program between two batches so the
sessions close their files (`end_utc` in the metadata).

Checks (`tests/test_rf_dqpsk.py`): the RTCM3 field parser equals `decode_packet` on 1005, 1033, GPS/Galileo MSM4 and
broken packets (the maths library may differ in the last digit of a float); the program on a synthetic wideband capture
with one DQPSK burst records the PICH's CSM and three RTCM3 packets, the metadata and the status snapshot, and the
recorded channel IQ run through the Python receiver gives the same bursts bit for bit. Frames and status of
rf_backend.exe on the 20261118_130058 capture are still byte-identical to the Python backend's.

### The all-channel scan (`dqpsk_scan.py` in C)

`"scan"` in the plan: the confirmation branches' filters and the raster. The detector is the monitors' per-frame hook
(`Monitors.on_powers`: the channel powers of each spectrum frame, 10 a second, whether or not the unknown-signal marks
are on). `ScanScheduler` is in C (`sched_update`; `tests/test_rf_dqpsk.py::test_scan_scheduler_matches_python` compares it
with the Python class on random power sequences: the same assign / release actions, frame by frame). A branch retuned to
a loud channel (`sd_xl_set_center`) drops the first 0.1 s, opens a session of its own (source `scan`, the visits'
confirmed bursts added to the published snapshot, `"scan": true`), and a visit that confirmed nothing deletes its files.
Checked on a synthetic capture: a stream of bursts on a channel nobody listed is found, a branch confirms the later
bursts, and the noise-only visits leave nothing.

Not done: live DQPSK traffic (the recordings hold no valid RTCM3 packets), a live run on a HackRF.

### IP client (remote IQ and frame servers)

2026-12-15: The native controller now starts client and server modes (see
`RF_NETWORK_MIGRATION_PLAN.md`). Its asynchronous metadata probe uses the C client,
adopts the remote raster for the session, and restores the local profile on stop.
Both the planner and backend check the authenticated metadata again before receiving.
Network mode requires the native planner/backend and does not fall back to Python.
IQ cf32/cs16/cs8 and frame delivery have also been tested C-server to C-client on
loopback with a recorded capture. Real SDR / second-PC validation is still pending.

With `--rf-remote HOST [--rf-port N]` (client mode of the GUI; the token is `STD_T98_RF_TOKEN`) the plan builder (rfplan_plan.exe, which
links `app/core/rf/chanbank/remote_iq_client.c`) does the server's handshake for the stream's metadata, checks it as `client_config` does and
compares it with the local configuration (as the Python backend does). An IQ server (cf32 / cs16 / cs8) gives the usual plan with a front end
that does no resampling and a `"remote": {host, port, format, sample_rate}` block: rf_backend.exe then reads the stream instead of opening a
radio (a reader thread keeps one second of samples; a full buffer, a sequence gap or 5 s of silence end the program with the reason). A frame
server (`frames-v1`) gives `{"relay": {host, port}}`: the program passes the frames on to the protocol service and publishes `rf_network`.
The client is compared with the Python plan in test_rfplan_plan.py (11 cases) and runs against core/rf/remote_iq.py's IQServer in
test_rf_backend_remote.py (float32 exactly the frames of the same capture from a file; 16 bit within a hair; a wrong token; the relay).
2026-12-16: The native supervisor's `--replay` path now uses the native planner and backend,
with post-resampler input, real-time pacing and partial-tail handling. The original sample-clock
test replay remains available. See [RF_REPLAY.md](RF_REPLAY.md).
Still not in C: the FramePacket check of relayed frames (the protocol service rejects a malformed one).

### IP server (std_t98_rf_server.py)

In server mode the supervisor runs rfplan_plan.exe with `--as-rf-server` in front of the server's arguments (`--rf-listen`, `--rf-port`, `--rf-max-clients`,
`--rf-iq-format cs16|cs8|cf32|frames`, the usual configuration) and rf_backend.exe with the plan. The plan's `"server"` block holds the listen address, port, client
limit, the format and the stream's metadata text (exactly what `stream_metadata` dumps; compared in test_rfplan_plan.py). rf_server.c is IQServer: a listener,
the challenge/response with the token, a queue of 16 packets per client (a client that falls behind is told why and dropped; the producer never waits), keepalives in
the frames format, and the `rf_network` status twice a second. The IQ formats send the DC-corrected stream after the resampler (the program's front end; no bank work is
used), the frames format runs the receiver's whole pipeline and sends the correlator's frames. Weak/dual demodulation in the frames format is native as well.
Tests (test_rf_backend_server.py, with the Python IQClient): the 16 and 8 bit packets are exactly `encode_iq` of the float packets, the frames are the
program's own frames for the same capture, a wrong token is refused. Not yet run with a real radio and a second PC.
