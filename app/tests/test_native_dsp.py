# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The DQPSK branches' filters in C (core/rf/native_dsp.py) against the GNU Radio blocks they replace."""
import numpy as np
import pytest

from core.rf import native_dsp, native_firdes

pytestmark = pytest.mark.skipif(not native_dsp.available(), reason="chanbank.dll without streamdsp")

gr = pytest.importorskip("gnuradio.gr")
from gnuradio import blocks, filter as grfilter  # noqa: E402

RATE, DECIM = 800_000.0, 8                       # the branches: 800 kS/s -> 100 kS/s -> 96 kS/s (24/25)


def _through_gnuradio(block, x):
    tb = gr.top_block()
    source, sink = blocks.vector_source_c(x.tolist(), False), blocks.vector_sink_c()
    tb.connect(source, block, sink)
    tb.run()
    return np.array(sink.data(), dtype=np.complex128)


def _signal(n, seed=2):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)


def _run(block, x, sizes):
    parts, position = [], 0
    for size in sizes:
        if position >= len(x):
            break
        chunk = x[position:position + size]
        position += len(chunk)
        out = np.empty(int(len(chunk) * block.native_ratio) + 16, np.complex64)
        parts.append(out[:block.work([chunk], [out])].copy())
    return np.concatenate(parts)


def _aligned_error(got, expected):
    """Relative error after removing one constant complex gain (GNU Radio's phase is float32 and starts elsewhere)."""
    n = min(len(got), len(expected)) - 200
    a, b = np.asarray(got[100:100 + n], np.complex128), np.asarray(expected[100:100 + n], np.complex128)
    gain = np.vdot(b, a) / np.vdot(b, b)
    return np.linalg.norm(a - gain * b) / np.linalg.norm(a), gain


@pytest.mark.parametrize("center", [0.0, 123_456.0, -87_654.0])
def test_the_translating_decimating_fir_matches_gnu_radio(center):
    x = _signal(200_000)
    taps = native_firdes.low_pass(1, RATE, 9000, 3000)
    expected = _through_gnuradio(grfilter.freq_xlating_fir_filter_ccc(DECIM, taps, center, RATE), x)
    mine = native_dsp.FreqXlatingFIR(DECIM, taps, center, RATE)
    got = _run(mine, x, [len(x)])
    assert abs(len(got) - len(expected)) <= 1
    error, gain = _aligned_error(got, expected)
    assert error < (1e-5 if center == 0 else 5e-3), (error, gain)     # the rest is GNU Radio's float32 phase drift
    assert abs(abs(gain) - 1.0) < 1e-3


def test_the_resampler_matches_gnu_radio_to_float_precision():
    x = _signal(120_000, seed=5)
    expected = _through_gnuradio(
        grfilter.rational_resampler_ccc(interpolation=24, decimation=25, taps=[], fractional_bw=0), x)
    mine = native_dsp.RationalResampler(24, 25)
    got = _run(mine, x, [len(x)])
    assert abs(len(got) - len(expected)) <= 2
    error, gain = _aligned_error(got, expected)
    assert error < 2e-5 and abs(gain - 1) < 1e-4, (error, gain)
    assert np.allclose(mine.taps(), np.array(grfilter.rational_resampler_ccc(24, 25, [], 0).taps()), atol=1e-6)


def test_the_two_in_series_are_what_the_branch_builds():
    x = _signal(300_000, seed=9)
    taps = native_firdes.low_pass(1, RATE, 9000, 3000)
    translator = grfilter.freq_xlating_fir_filter_ccc(DECIM, taps, 50_000.0, RATE)
    resampler = grfilter.rational_resampler_ccc(interpolation=24, decimation=25)
    tb = gr.top_block()
    source, sink = blocks.vector_source_c(x.tolist(), False), blocks.vector_sink_c()
    tb.connect(source, translator, resampler, sink)
    tb.run()
    expected = np.array(sink.data(), dtype=np.complex128)
    first, second = native_dsp.FreqXlatingFIR(DECIM, taps, 50_000.0, RATE), native_dsp.RationalResampler(24, 25)
    middle = _run(first, x, [len(x)])
    got = _run(second, middle, [len(middle)])
    assert _aligned_error(got, expected)[0] < 5e-3


def test_any_chunking_gives_the_same_samples():
    x = _signal(180_000, seed=3)
    taps = native_firdes.low_pass(1, RATE, 9000, 3000)
    rng = np.random.default_rng(1)
    sizes = [int(v) for v in rng.integers(1, 20_000, 40)] + [100_000]
    for make in (lambda: native_dsp.FreqXlatingFIR(DECIM, taps, 31_250.0, RATE),
                 lambda: native_dsp.RationalResampler(24, 25)):
        whole, split = _run(make(), x, [len(x)]), _run(make(), x, sizes)
        assert len(whole) == len(split)
        assert np.allclose(whole, split, atol=1e-5)


def test_the_centre_can_change_while_running_and_the_phase_continues():
    taps = native_firdes.low_pass(1, RATE, 9000, 3000)
    block = native_dsp.FreqXlatingFIR(DECIM, taps, 0.0, RATE)
    tone = np.exp(2j * np.pi * 100_000.0 * np.arange(80_000) / RATE).astype(np.complex64)
    out = _run(block, tone, [80_000])
    assert np.mean(np.abs(out[200:])) < 0.01                  # a tone 100 kHz away is filtered out
    block.set_center_freq(100_000.0)                          # now it is at the centre
    out = _run(block, tone, [80_000])
    assert np.mean(np.abs(out[400:])) > 0.9
    assert np.std(np.angle(out[400:])) < 0.05                 # a steady phase: DC after the translation
