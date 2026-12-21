# Native weak, dual and diversity reception

2026-12-16: the native planner and `rf_backend.exe` now implement all three modes.
The normal controller startup does not require Python for these flags.

- `--weak-demod`: 1800 Hz pre-discriminator cutoff and 0.10 sync threshold.
  Frequencies listed by `--ralcwi-frequencies` retain the standard 2200 Hz filter.
  Their samples, power, lookback and refinement all follow that filter.
- `--dual-demod`: standard and weak banks consume the same channelized IQ.
  Independent correlators share the call-head search budget. A native slot selector
  emits both candidates for a matching slot; the protocol service chooses after decoding.
  This flag takes precedence over `--weak-demod`.
- `--diversity-config PROFILE`: two local SDR pipelines run in separate native threads.
  The second profile retains its radio, gain, squelch and calibration; the primary
  supplies the channel geometry and band. Distinct device serials/indices are required.
  Matching frames teach clock offset, drift and changes caused by lost USB samples.
  Dual reception on both radios can supply up to eight 192-symbol candidates per slot.

The diversity selector bounds pending frames, deduplicates lookback/backfill, tracks
missing slots and preserves monotonically increasing packet timestamps. Band changes
reset pending selection and reach both radios. A secondary open/read failure is logged
and primary reception continues. Shutdown joins the secondary before closing the frame
output. FFTW planning and destruction are serialized; correlator sort contexts are local
to each thread.

Diversity requires local SDR input. Replay and remote IQ can use weak/dual demodulation;
the RF server's frames format also supports them. An IQ-only server does not demodulate.
Explicit Python planner/fallback paths retain their original implementation.

Validation:

- `test_rf_weak_native.py`: actual saved IQ, weak/dual and RALCWI override; exact frame
  bytes with identical FIR coefficients. The standalone C++ FIR designer retains its
  existing float tolerance versus GNU Radio (within 2e-6 of the largest coefficient),
  so independently designed coefficients can change soft-symbol rounding.
- `test_rf_frame_selector_native.py`: randomized packet equality against both Python
  selectors, clock drift/USB jumps, stalled/lost source, reset and invalid input.
- `test_rf_diversity_native.py`: two saved-IQ pipelines, dual on both, secondary failure,
  independent profiles, two synthetic SDRs, shared band change and graceful shutdown.
- Existing standard replay, controller startup and RF network regression tests.

Live validation with two physical SDRs has not been performed; the running receiver
was left in place. New binaries take effect on the next receiver/application start.
