# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C front end (core/rf/frontend.py, chanbank/frontend.c) gives the samples of the GNU Radio blocks it replaces:
rotator -> rational resampler -> CorrectIQ -> PFB channelizer, at the backend's real settings."""
import numpy as np
import pytest

from core.rf import frontend

gr = pytest.importorskip("gnuradio.gr")
from gnuradio import blocks, filter  # noqa: E402
from gnuradio.fft import window  # noqa: E402
from gnuradio.filter import pfb  # noqa: E402

from core.rf.backend_config import BackendConfig, apply_band, build_channel_map, derive_rates, resolve_lo_offset  # noqa: E402
from core.rf.correct_iq import CorrectIQ  # noqa: E402
from core.rf.lo_offset import phase_increment  # noqa: E402

pytestmark = pytest.mark.skipif(not frontend.available(), reason="chanbank.dll without fe_create")


class Setup:
    """The backend's HackRF / 97 channel / 2 MS/s settings, or a plain one for the no-resampler case."""

    def __init__(self, interp, decim, nfft=128, channels=97, rate_in=2_000_000.0, lo=350_000.0):
        self.interp, self.decim, self.nfft, self.channels = interp, decim, nfft, channels
        mid = rate_in * interp / decim
        cutoff = mid / nfft / 2
        self.pfb_taps = np.array(filter.firdes.low_pass_2(1.0, mid, cutoff, cutoff * 0.5, 80.0,
                                                           window.WIN_BLACKMAN_HARRIS), dtype=np.float32)
        self.resampler_taps = None
        self.phase_inc = phase_increment(lo, rate_in) if lo else None
        self.map = build_channel_map(nfft, channels)
        if (interp, decim) != (1, 1):
            probe = filter.rational_resampler_ccc(interpolation=interp, decimation=decim, taps=[], fractional_bw=0)
            self.resampler_taps = np.real(np.array(probe.taps(), dtype=np.complex128)).astype(np.float32)

    def reference(self, x, correct=True):
        """What the GNU Radio chain makes of ``x``: (resampled, corrected, [channel arrays])."""
        tb = gr.top_block()
        if self.phase_inc is not None:
            # GNU Radio's rotator_cc turns a float32 phase and drifts (1 % of the signal after 260 000 samples,
            # growing with time); the C one is exact to 1e-7. The rotator is checked against the exact
            # formula below, the rest of the chain against the blocks, from the exactly rotated input.
            x = (x.astype(np.complex128) * np.exp(1j * self.phase_inc * np.arange(len(x)))).astype(np.complex64)
        source = blocks.vector_source_c(x.tolist(), False)
        previous = source
        if (self.interp, self.decim) != (1, 1):
            resampler = filter.rational_resampler_ccc(interpolation=self.interp, decimation=self.decim, taps=[],
                                                      fractional_bw=0)
            tb.connect(previous, resampler)
            previous = resampler
        pre_sink, cor_sink = blocks.vector_sink_c(), blocks.vector_sink_c()
        tb.connect(previous, pre_sink)
        corrector = CorrectIQ(correct)
        tb.connect(previous, corrector, cor_sink)
        channelizer = pfb.channelizer_ccf(self.nfft, self.pfb_taps, 1.0)
        channelizer.set_channel_map(self.map)
        tb.connect(corrector, channelizer)
        sinks = []
        for port in range(self.nfft):
            sink = blocks.vector_sink_c() if port < self.channels else blocks.null_sink(gr.sizeof_gr_complex)
            tb.connect((channelizer, port), sink)
            sinks.append(sink)
        tb.run()
        return (np.array(pre_sink.data(), np.complex64), np.array(cor_sink.data(), np.complex64),
                [np.array(sink.data(), np.complex64) for sink in sinks[:self.channels]])

    def native(self, x, chunks, correct=True):
        fe = frontend.FrontEnd(self.nfft, self.pfb_taps, self.interp, self.decim, self.resampler_taps,
                               self.phase_inc, self.map[:self.channels], correct)
        pre, cor, channels = [], [], [[] for _ in range(self.channels)]
        position = 0
        for size in chunks:
            if position >= len(x):
                break
            chunk = np.ascontiguousarray(x[position:position + size])
            position += len(chunk)
            cap = max(int(len(chunk) * self.interp / self.decim) + 4, 8)
            out_pre, out_cor = np.empty(cap, np.complex64), np.empty(cap, np.complex64)
            grid = np.empty((self.channels, fe.max_steps(cap)), np.complex64)
            count, steps = fe.process(chunk, out_pre, out_cor, grid)
            pre.append(out_pre[:count].copy())
            cor.append(out_cor[:count].copy())
            for channel in range(self.channels):
                channels[channel].append(grid[channel, :steps].copy())
        return (np.concatenate(pre), np.concatenate(cor), [np.concatenate(parts) for parts in channels])


def _signal(n, seed=7):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    x = 0.05 + 0.03j + 0.2 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))     # noise on a DC offset
    for hz, amplitude in ((-250_000, 0.3), (130_000, 0.15), (520_000, 0.2)):               # carriers across the band
        x = x + amplitude * np.exp(2j * np.pi * hz * t / 2e6)
    return x.astype(np.complex64)


def _relative_error(got, expected):
    n = min(len(got), len(expected))
    assert n > 0 and abs(len(got) - len(expected)) <= 130, (len(got), len(expected))
    return np.max(np.abs(got[:n] - expected[:n])) / max(np.sqrt(np.mean(np.abs(expected[:n]) ** 2)), 1e-12)


@pytest.fixture(scope="module")
def backend_case():
    setup = Setup(2, 5)
    x = _signal(260_000)
    return setup, x, setup.reference(x)


def test_every_stage_matches_the_gnu_radio_blocks(backend_case):
    setup, x, (pre, cor, channels) = backend_case
    got_pre, got_cor, got_channels = setup.native(x, [len(x)])
    assert _relative_error(got_pre, pre) < 1e-5            # rotator + resampler
    assert _relative_error(got_cor, cor) < 1e-5            # + DC correction
    errors = [_relative_error(got, ref) for got, ref in zip(got_channels, channels)]
    assert max(errors) < 1e-4, max(errors)                 # all 97 channels of the channelizer


def test_any_chunking_gives_the_same_samples(backend_case):
    setup, x, _ = backend_case
    whole = setup.native(x, [len(x)])
    rng = np.random.default_rng(1)
    sizes = [int(v) for v in rng.integers(1, 30_000, 60)] + [100_000] * 4
    split = setup.native(x, sizes)
    assert np.array_equal(split[0], whole[0][:len(split[0])]) or _relative_error(split[0], whole[0]) < 1e-6
    assert _relative_error(split[1], whole[1]) < 1e-6
    for got, ref in zip(split[2], whole[2]):
        assert _relative_error(got, ref) < 1e-5


def test_the_correction_can_be_switched_off(backend_case):
    setup, x, _ = backend_case
    pre, cor, _channels = setup.reference(x, correct=False)
    fe = frontend.FrontEnd(setup.nfft, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc,
                           setup.map[:setup.channels], correct=False)
    out_pre, out_cor = np.empty(100_000, np.complex64), np.empty(100_000, np.complex64)
    grid = np.empty((setup.channels, fe.max_steps(100_000)), np.complex64)
    chunk = np.ascontiguousarray(x[:200_000])
    count, _steps = fe.process(chunk, out_pre, out_cor, grid)
    assert np.array_equal(out_pre[:count], out_cor[:count])                       # nothing removed
    assert _relative_error(out_cor[:count], cor[:count]) < 1e-5


def test_switched_on_live_the_dc_estimate_that_kept_running_is_used_at_once():
    setup = Setup(1, 1, lo=0.0, rate_in=800_000.0)
    fe = frontend.FrontEnd(128, setup.pfb_taps, 1, 1, None, None, setup.map[:97], correct=False)
    rng = np.random.default_rng(4)
    x = (0.1 + 0.05j + 0.02 * (rng.standard_normal(600_000) + 1j * rng.standard_normal(600_000))).astype(np.complex64)
    out, cor = np.empty(300_000, np.complex64), np.empty(300_000, np.complex64)
    grid = np.empty((97, fe.max_steps(300_000)), np.complex64)
    fe.process(np.ascontiguousarray(x[:300_000]), out, cor, grid)
    assert np.array_equal(out, cor)                                    # off: nothing removed ...
    fe.set_correct(True)                                               # ... but the estimate kept running (e^-3 of the DC left)
    fe.process(np.ascontiguousarray(x[300_000:]), out, cor, grid)
    assert abs(out.mean()) > 0.1 and abs(cor[:1000].mean()) < 0.1 * abs(out[:1000].mean())


def test_a_recording_at_the_channelizer_rate_needs_no_resampler_or_rotator():
    setup = Setup(1, 1, lo=0.0, rate_in=800_000.0)
    x = _signal(120_000, seed=3)
    pre, cor, channels = setup.reference(x)
    got_pre, got_cor, got_channels = setup.native(x, [50_000, 70_000])
    assert np.array_equal(got_pre, x) and _relative_error(got_cor, cor) < 1e-5
    assert max(_relative_error(got, ref) for got, ref in zip(got_channels, channels)) < 1e-4


def test_the_rotator_is_exact_over_a_long_run():
    setup = Setup(1, 1, lo=0.0, rate_in=2_000_000.0)
    inc = 2 * np.pi * 350_000.0 / 2_000_000.0
    fe = frontend.FrontEnd(128, setup.pfb_taps, 1, 1, None, inc, setup.map[:97], correct=False)
    n = 1_000_000
    x = _signal(n)
    out, cor = np.empty(n, np.complex64), np.empty(n, np.complex64)
    grid = np.empty((97, fe.max_steps(n)), np.complex64)
    fe.process(x, out, cor, grid)
    exact = x.astype(np.complex128) * np.exp(1j * inc * np.arange(n))
    assert np.max(np.abs(out - exact)) / np.sqrt(np.mean(np.abs(exact) ** 2)) < 1e-5


def test_the_rotator_phase_can_change_while_running():
    setup = Setup(1, 1, lo=0.0, rate_in=800_000.0)
    fe = frontend.FrontEnd(128, setup.pfb_taps, 1, 1, None, 0.1, setup.map[:97], correct=False)
    x = np.ones(1000, np.complex64)
    out, cor = np.empty(1000, np.complex64), np.empty(1000, np.complex64)
    grid = np.empty((97, fe.max_steps(1000)), np.complex64)
    fe.process(x, out, cor, grid)
    assert abs(out[500] - np.exp(0.1j * 500)) < 1e-5
    fe.set_phase_inc(-0.2)
    fe.process(x, out, cor, grid)                                                 # continues from the same phase
    expected = np.exp(1j * (0.1 * 1000 - 0.2 * np.arange(1000)))
    assert np.max(np.abs(out - expected)) < 1e-4


def test_the_channel_map_can_change_while_running(backend_case):
    setup, x, _ = backend_case
    fe = frontend.FrontEnd(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97])
    out, cor = np.empty(100_000, np.complex64), np.empty(100_000, np.complex64)
    grid = np.empty((97, fe.max_steps(100_000)), np.complex64)
    chunk = np.ascontiguousarray(x[:100_000])
    _count, _steps = fe.process(chunk, out, cor, grid)
    fe2 = frontend.FrontEnd(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97])
    fe2.process(chunk, out, cor, grid.copy())
    shifted = [(b + 3) % 128 for b in setup.map[:97]]
    fe.set_channel_map(shifted)
    count, steps = fe.process(np.ascontiguousarray(x[100_000:200_000]), out, cor, grid)
    mirror = np.empty_like(grid)
    fe2.set_channel_map(setup.map[:97])
    fe2.process(np.ascontiguousarray(x[100_000:200_000]), out, cor, mirror)
    # every channel now carries the bin that is 3 higher: that is the next channel's signal, not its own
    assert not np.allclose(grid[10, :steps], mirror[10, :steps], atol=1e-3)


def test_output_that_does_not_fit_is_refused_not_overrun():
    setup = Setup(2, 5)
    fe = frontend.FrontEnd(128, setup.pfb_taps, 2, 5, setup.resampler_taps, None, setup.map[:97])
    chunk = np.zeros(10_000, np.complex64)
    small = np.empty(100, np.complex64)
    grid = np.empty((97, fe.max_steps(100)), np.complex64)
    with pytest.raises(ValueError, match="too small"):
        fe.process(chunk, small, small.copy(), grid)
    assert fe.max_input(1000) * 2 // 5 + 2 <= 1000


def test_the_c_front_end_is_far_cheaper_than_the_blocks_it_replaces():
    import time
    setup = Setup(2, 5)
    x = _signal(2_000_000, seed=2)
    fe = frontend.FrontEnd(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97])
    cap = 100_000
    out, cor = np.empty(cap, np.complex64), np.empty(cap, np.complex64)
    grid = np.empty((97, fe.max_steps(cap)), np.complex64)
    size = fe.max_input(cap)
    started = time.process_time()
    for at in range(0, len(x) - size, size):
        fe.process(np.ascontiguousarray(x[at:at + size]), out, cor, grid)
    seconds = time.process_time() - started                      # for 1 s of signal at 2 MS/s
    assert seconds < 0.25, seconds                                # the GNU Radio chain needs ~0.5 s of CPU for it
