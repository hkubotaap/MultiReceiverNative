# Receive core (package 5) — C per-frame work

Owner: Claude. Module: `native_ui/src/receive_core_py.c` → `app/core/native/receive_core_<hash>.pyd` (manifest
`receive_core.json`, built and installed by the package block in `native_ui/CMakeLists.txt`), loaded by
`core.native_receive`; `T98_RECEIVE_REFERENCE=1` selects the Python reference.

## Why this first

`VoicePlayback.decode` (live audio of every channel, recording repair, playback) was profiled on 14 real plain
recordings (3,023 bursts): about 45% of the time went to the voice FEC report (`ambe_adapter.fec_demod_with_errors`),
which rebuilt per bit in Python what the codec DLL already exports as `ambe2_fec` (FEC-HARD-P23-v1: Golay(23,12)
with the punctured parity, PN mask, `failure = e0 == 4`), plus the INFO49 → T49 bit order. The codec itself
(`_ambe2phaseshelf.dll`) took about 9%, `decode` and the Python wrappers around the earlier C helpers about 25%.

## 2026-12-04 step 1: FEC report

`fec_setup` binds the address of `ambe2_fec` in the decoder DLL that `ambe2.fast` loaded, the DIBIT36 format code
and `bitio.T49_Q`; `fec_report` / `fec_reports` return the same frozen `FecResult` objects. `VoicePlayback` passes
its four blocks in one call when it uses the default FEC. Anything else (no decoder, input that is not 9 bytes of
`bytes`/`bytearray`, an injected FEC) uses the previous Python, so errors (`ValueError`, `ImportError`) are unchanged.

Validation: `app/tests/test_receive_core_native.py` — 30,000 random blocks and 30,000 valid codewords with 0..6
flipped bits equal the reference (payload, c0 and total errors, type), batch and bytearray forms, refusals; a
150-packet `VoicePlayback` run gives identical PCM, payloads, recording actions and reasons with and without the C
FEC. Separately 200,000 random blocks matched. Full pytest: same failure set as f4e4b90; related tests pass on the
reference.

Real recordings (14 plain calls, 3,023 bursts, offline render incl. 48 kHz upsampling, best of 3): 910 → 653 µs
per burst, identical PCM.

## 2026-12-04 step 2: soft codeword check

After step 1 a new profile put a third of the time in `IndependentAmbe.soft_quality_bad` (recordings carry the
soft-decision codewords): per-bit Python de-interleave and `soft_fec_decode` for each block. `soft_quality_bad` in the
module de-interleaves both blocks with `bitio.T.INTERLEAVE` (bound by `soft_setup`), checks the soft word with the
codec's `ambe2_fec` (no errors, same c2/c3; otherwise None, as the InputInvalid path) and grades the hard-bit
distances exactly as before. 20,000 (raw, soft) pairs with 0..8 flipped bits, non-codewords and identical blocks give
the reference result (True / False / None all seen). Full pytest: same failure set as f4e4b90.

Real recordings (same 3,023 bursts): 907 -> 420 us per burst with both steps, identical PCM. What remains is spread
over the codec's synthesis (`fast._decode_into`, real work) and the Python/ctypes wrappers of the per-step C helpers
(pitch concealment, AGC, statistics, block policy, key quality), each tens of microseconds.

## 2026-12-04 step 3: the playback core (NativePlayback)

`playback_core.c` holds one call's whole VoicePlayback state (identity / data run / key state, analysis key, voice
statistics ring, pitch concealer history and counters, speech AGC, native reception counters, quality gain, lost
PCM, the codec handle) and runs `decode` and `conceal_missing` step for step as VoicePlayback does, calling the same
kernels its helpers call: `listening_dsp.c`, `reception_stats.c`, `library_decode.c` and the privacy `secret.c` are
compiled into this module from the same sources, the codec DLL entry points and NumPy's BLAS dot (pitch estimate)
are bound by address, and the constants VoicePlayback takes from Python (T49 order, interleave, `.8 ** run` decay
gains, `MAX_FILLED_FRAMES`, shelf gains, AGC coefficients) are passed from Python, not retyped.
`core.audio.native_playback.NativePlayback` offers the interface recording playback and repair use; Python only
reads each packet's and the options' values with Python's rules. It takes AMBE+2 RAW 3600 bursts with the default
regenerated-phase decoder when VoicePlayback would itself use the native kernels (`available()`); anything else
(RALCWI, research engines, unusual metadata) stays with VoicePlayback.

`offline_render` (recording playback, 記録確認ツール) now decodes with NativePlayback when it takes every burst of the
recording and the options; repair still uses VoicePlayback (its packets stream from the metadata; next step).

Validation: `test_native_playback.py` — 9 option sets (AGC, listening, pitch/CRC concealment, quality minimum, soft
FEC, shelf, RICH) x 4 random 160-burst calls with codeword errors, gaps, data bursts, soft codewords, SACCH types,
key changes and interleaved `conceal_missing`: PCM, payloads, actions, reasons, secret and upsampled output equal at
every step. Real recordings of one day: 600 recordings (374 secret, 226 plain) x 2 option sets, 35,764 bursts, and
the 374 secret ones with keys x 2, 21,290 bursts: no difference (8 kHz, 48 kHz, actions, reasons). `render()` itself
on 150 recordings: identical digest with and without the module. Full pytest: same failure set as f4e4b90.

Speed (playback loop incl. 48 kHz upsampling): plain/keyless 322 -> 148 us per burst, secret with key 439 -> 177 us;
`render()` of 150 recordings 4.3 -> 2.2 s.

## 2026-12-04 step 4: repair decodes with NativePlayback

`repair_execution.run` first reads the copy-free sources once (`native_decoder`): every frame row of the EDU is
turned into its packet by the same builder the repair loop uses, with the repair's own settings
(`listen_preserve_audio` off). When NativePlayback takes all of them (and the key is an int), the repair API's
decoder constructor is NativePlayback; anything it does not take, or any problem reading the sources (which the
repair itself then reports), keeps VoicePlayback. The repair coordinator, loop, staging and publication are
unchanged; the tests that change a source during decoding now hook whichever decoder runs.

Validation: `test_repair_uses_native_playback_and_writes_the_same_files` (3 option sets, gaps / parity errors /
data bursts in the metadata): EDU and WAV byte-identical to a VoicePlayback repair. Real recordings: 200 secret
recordings of one day, copied, repaired with key 301 both ways: all 200 on NativePlayback, EDU and WAV identical,
9.4 -> 6.5 s (file I/O and the source pre-read included). Full pytest: same failure set as f4e4b90.

## 2026-12-04 step 5: live audio decodes with the C core (LivePlayback)

The audio service's call decoder and the secret replay's decoder factory are now
`core.audio.native_playback.LivePlayback`. It decodes on NativePlayback while that takes the call's packets, key
and options; at the first one it does not take (a playback engine switched during the call, unusual metadata) it
hands the call to a VoicePlayback carrying the whole state: the codec state (`ambe2_get_state` ->
`ambe2_set_state`), last good block, pitch concealer, prefed count and pending lost PCM, identity / data run /
key analysis / voice statistics, quality gain, speech AGC, reception counters and window (the
`reception_native.State` bytes) and their metadata, CRC window, reason and actions, and the upsampler state.
From then on the call is VoicePlayback's. Without the module, LivePlayback is VoicePlayback from the start.

What the service reads from the decoder is offered by NativePlayback itself: `agc.gain` / `agc.new_segment()` (C
state), `crc_window`, `reception` (`snapshot()`, `percent`, `short_percent`, `revision` / `published_revision`,
counters read from C), `vocoder_error`, `secret`, `last_reason`, `recording_actions`.

New C accessors: `t98pb_agc`, `t98pb_agc_new_segment`, `t98pb_reception`, `t98pb_handoff`, `t98pb_concealment`,
`t98pb_codec_state`.

Validation: `test_live_playback_matches_voice_playback` (9 option sets x 3 random calls, the service's own order:
AGC segments, secret from trusted control, decode, lost-burst fill, reception / CRC values, upsampling) equal at
every step; `test_handoff_continues_the_call_identically` (hand-off at bursts 1, 9, 40, 77, 130: the VoicePlayback
continues exactly as the reference); an unusual packet and an engine switch mid-call hand off and stay equal.
Real recordings in the live order: 400 recordings, 13,049 bursts, no difference, no hand-off needed, 4.7 -> 2.2 s.
Full pytest: same failure set as f4e4b90.

## 2026-12-04 step 6: packets read in C; the repair loop decodes through the C frame API

`playback_packet_values` reads a packet with `native_playback._reference_packet_values`' rules in C: the same
comparisons (`!=` without identity shortcut, `in` on VOICE_CONTROL_MSG_TYPES, truthiness), `bytes.fromhex` for the
soft codewords and the same ranges. Anything outside plain types (another packet class, dict subclasses, str /
float numbers in the soft errors, ...) returns NotImplemented and the Python reference decides, so results and
exception types are the reference's (`test_packet_values_in_c_match_the_reference`, 3,000 packets with odd values).
`playback_decode_packet` decodes a packet object directly; the capsule now carries the call's CRC window and the
reception metadata (csm, updated, revision), updated by every decode, so NativePlayback.decode has no Python
per-frame work left.

`playback_frame_api()` (capsule `t98.playback_frame_api`, `playback_frame_api.h`) is the per-frame entry for other
native modules. The repair loop (`repair_loop.c`, all `_receiver_json` repair loop variants) asks the decoder for
`repair_frame_api(settings)` once and then decodes each frame in C: PCM, actions and reason come back as C values,
no decoder method or attribute is called. At the first frame the C core does not take it calls `decoder.decode`
and stays on the Python path for the rest of the recording.

The repair and recording playback decoder is now LivePlayback, as live audio: the pre-scan of every frame
(`native_decoder` reading RAW/EDU once more, `offline_render._decoder` building every packet) is gone, since
LivePlayback hands a call it cannot take to VoicePlayback with its whole state at that frame. An injected decoder
constructor (tests) is kept.

Validation: repair with a frame the C core does not take in the middle (hand-off) and without (C frame API only,
Python decode must not be called) byte-identical to VoicePlayback under 3 option sets; 200 real secret recordings
repaired both ways identical; `render()` of 150 recordings same digest; live order 400 recordings identical. Repair
of 60 real recordings 2.6 -> 2.0 s (mostly file operations); the repair loop itself no longer calls Python per
frame. Full pytest: same failure set as f4e4b90.

## Remaining in package 5

The rest of `VoicePlayback.decode` (packet preparation, gates, key/PN, block policy, concealment, AGC, quality
gain) still runs as Python that calls separate C helpers per step, with its state on the Python object (read and
written by other modules, e.g. `receive_control`, `listening_dsp` helpers, the audio service). Next: move that
per-packet control and its state into this module behind the same attributes. Package 1's remaining work (the
repair loop's decoder/packet exchange) depends on it.
