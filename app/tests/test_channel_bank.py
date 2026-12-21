# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C channel bank (core/rf/chanbank) against the GNU Radio per-channel chain it replaces."""
import math

import numpy as np
import pytest

from core.rf import channel_bank

pytestmark = pytest.mark.skipif(not channel_bank.available(), reason="chanbank library not built")

PFB_RATE = 6250.0
INTERP = 10
DEMOD_RATE = PFB_RATE * INTERP
BAUD = 2400
SPS = DEMOD_RATE / BAUD
FM_GAIN = DEMOD_RATE / (2 * math.pi * 315)


def _rx_taps(weak=False):
    from firdes import make_rrc_taps, make_rx_taps
    taps = (make_rrc_taps if weak else make_rx_taps)(DEMOD_RATE, BAUD, 0.2, int(SPS) * 20)
    return [tap * 0.23 for tap in taps]


def _resampler_taps(weak=False):
    from gnuradio import filter
    from gnuradio.fft import window
    taps = []
    if weak:
        taps = filter.firdes.low_pass(float(INTERP), DEMOD_RATE, 1600.0, 600.0, window.WIN_HAMMING)
    return filter.rational_resampler_ccc(interpolation=INTERP, decimation=1, taps=taps, fractional_bw=0).taps()


def _signal(seconds, seed, offset_hz=120.0, snr_db=18.0, gap=None):
    """4FSK at 2400 Bd (+-315/945 Hz) sampled at the PFB output rate, with noise."""
    rng = np.random.default_rng(seed)
    nsym = int(seconds * BAUD)
    symbols = rng.choice([-3.0, -1.0, 1.0, 3.0], nsym)
    up = 64
    fine = np.repeat(symbols, up)
    kernel = np.hanning(up)
    kernel /= kernel.sum()
    freq = np.convolve(fine, kernel, mode="same") * 315.0 + offset_hz
    fine_rate = BAUD * up
    phase = 2 * np.pi * np.cumsum(freq) / fine_rate
    t = np.arange(int(seconds * PFB_RATE)) / PFB_RATE
    sig = np.exp(1j * np.interp(t, np.arange(len(phase)) / fine_rate, phase)) * 0.05
    noise = (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t))) * 0.05 * 10 ** (-snr_db / 20) / math.sqrt(2)
    out = (sig + noise).astype(np.complex64)
    if gap is not None:
        out[gap[0]:gap[1]] = noise[gap[0]:gap[1]] * 1e-3   # quiet stretch for the squelch
    return out


def _gr_symbols(samples, squelch_db, weak=False):
    from gnuradio import analog, blocks, digital, filter, gr
    tb = gr.top_block()
    src = blocks.vector_source_c(samples.tolist(), False)
    squelch = analog.simple_squelch_cc(squelch_db, 0.01)
    resamp = filter.rational_resampler_ccc(interpolation=INTERP, decimation=1,
                                           taps=_resampler_taps(weak) if weak else [], fractional_bw=0)
    demod = analog.quadrature_demod_cf(FM_GAIN)
    dc = filter.dc_blocker_ff(8192, True)
    fir = filter.fft_filter_fff(1, _rx_taps(weak), 1)
    sync = digital.symbol_sync_ff(digital.TED_GARDNER, SPS, 0.06, 1.1, 0.1, 0.02, 1,
                                  digital.constellation_bpsk().base(), digital.IR_MMSE_8TAP, 128, [])
    sink = blocks.vector_sink_f()
    tb.connect(src, squelch, resamp, demod, dc, fir, sync, sink)
    tb.run()
    return np.asarray(sink.data(), dtype=np.float32)


def _dsp(channels, squelch_db, weak=False, threads=1):
    return channel_bank.ChannelDsp(channels, INTERP, _resampler_taps(weak), squelch_db, 0.01, FM_GAIN, 8192,
                                   _rx_taps(weak), SPS, 0.06, 1.1, 0.1, 0.02, threads=threads)


def _c_symbols(dsp, inputs, chunks):
    out = [[] for _ in inputs]
    position = 0
    for size in chunks:
        part = [np.ascontiguousarray(x[position:position + size]) for x in inputs]
        for index, symbols in enumerate(dsp.process(part, size)):
            out[index].append(symbols)
        position += size
    return [np.concatenate(parts) if parts else np.zeros(0, np.float32) for parts in out]


def _chunks(total, rng):
    sizes = []
    while total > 0:
        size = int(min(total, rng.integers(1, 700)))
        sizes.append(size)
        total -= size
    return sizes


def _assert_close(c, ref):
    # The GR chain keeps the last few symbols queued; everything it emitted must match.
    assert len(c) >= len(ref) - 2
    n = min(len(c), len(ref))
    assert n > 1000
    diff = np.abs(c[:n] - ref[:n])
    # Float rounding (volk/FFTW vs this build) may move a squelch edge by a sample;
    # symbols are ~+-1, so the worst case stays two orders below a decision.
    assert float(np.max(diff)) < 0.05, float(np.max(diff))
    assert float(np.percentile(diff, 99)) < 1e-2


@pytest.mark.parametrize("weak", [False, True])
def test_matches_gnuradio_chain(weak):
    samples = _signal(6.0, seed=1)
    ref = _gr_symbols(samples, -100.0, weak)
    dsp = _dsp(1, -100.0, weak)
    c = _c_symbols(dsp, [samples], _chunks(len(samples), np.random.default_rng(7)))[0]
    _assert_close(c, ref)


def test_squelch_and_threads_and_chunking():
    rng = np.random.default_rng(3)
    inputs = [_signal(4.0, seed=10 + i, offset_hz=40.0 * i, gap=(8000, 14000) if i % 2 else None)
              for i in range(6)]
    refs = [_gr_symbols(x, -40.0) for x in inputs]
    dsp = _dsp(len(inputs), -40.0, threads=3)
    outs = _c_symbols(dsp, inputs, _chunks(len(inputs[0]), rng))
    for c, ref in zip(outs, refs):
        _assert_close(c, ref)
    # The squelch really closed on the quiet stretch: those symbols are ~0.
    assert np.count_nonzero(np.abs(refs[1]) < 1e-6) > 100


def test_disabled_channel_outputs_nothing():
    inputs = [_signal(1.0, seed=20), _signal(1.0, seed=21)]
    dsp = _dsp(2, -100.0, threads=2)
    dsp.set_enabled(1, False)
    out = dsp.process(inputs)
    assert len(out[0]) > 0 and len(out[1]) == 0
