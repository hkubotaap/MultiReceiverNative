# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""core/rf/native_firdes.py designs the same filters as GNU Radio's firdes, at the receiver's settings."""
import numpy as np
import pytest

from core.rf import native_firdes as nf

gr = pytest.importorskip("gnuradio.gr")
from gnuradio import filter as grfilter  # noqa: E402
from gnuradio.fft import window as grwindow  # noqa: E402


def _same(got, expected, tolerance=2e-7):
    assert len(got) == len(expected), (len(got), len(expected))
    assert np.max(np.abs(np.asarray(got, np.float64) - np.asarray(expected, np.float64))) <= tolerance * max(
        1.0, float(np.max(np.abs(expected))))


def test_the_channelizers_prototype_filter():
    # backend: low_pass_2(1, fs, cutoff, cutoff / 2, 80 dB, Blackman-Harris), 128 bins at 800 kS/s
    fs, cutoff = 800_000.0, 800_000.0 / 128 / 2
    _same(nf.low_pass_2(1.0, fs, cutoff, cutoff * 0.5, 80.0, nf.WIN_BLACKMAN_HARRIS),
          grfilter.firdes.low_pass_2(1.0, fs, cutoff, cutoff * 0.5, 80.0, grwindow.WIN_BLACKMAN_HARRIS))
    fs, cutoff = 300_000.0, 300_000.0 / 48 / 2                      # the built-in 30 channel geometry
    _same(nf.low_pass_2(1.0, fs, cutoff, cutoff * 0.5, 80.0, nf.WIN_BLACKMAN_HARRIS),
          grfilter.firdes.low_pass_2(1.0, fs, cutoff, cutoff * 0.5, 80.0, grwindow.WIN_BLACKMAN_HARRIS))


def test_windows_that_were_not_checked_are_refused():
    with pytest.raises(ValueError, match="not reproduced here"):
        nf.low_pass(1.0, 62_500.0, 2_800.0, 1_000.0, nf.WIN_BLACKMAN_HARRIS)


@pytest.mark.parametrize("window_type, name", [(nf.WIN_HAMMING, "WIN_HAMMING"), (nf.WIN_BLACKMAN, "WIN_BLACKMAN")])
def test_low_pass_with_each_window(window_type, name):
    for args in ((10.0, 62_500.0, 2_800.0, 1_000.0), (1.0, 800_000.0, 9_000.0, 3_000.0), (2.0, 125_000.0, 3_100.0, 700.0)):
        _same(nf.low_pass(*args, window_type), grfilter.firdes.low_pass(*args, getattr(grwindow, name)))


def test_the_per_channel_pre_filter_and_the_dqpsk_low_pass():
    # backend.pre_filter_taps: low_pass(interp, demod_rate, cutoff, PRE_TRANSITION_HZ, Hamming); DQPSK: low_pass(1, rate, 9000, 3000)
    _same(nf.low_pass(10.0, 62_500.0, 2_200.0, 1_000.0, nf.WIN_HAMMING),
          grfilter.firdes.low_pass(10.0, 62_500.0, 2_200.0, 1_000.0, grwindow.WIN_HAMMING))
    _same(nf.low_pass(1, 800_000.0, 9000, 3000), grfilter.firdes.low_pass(1, 800_000.0, 9000, 3000))


@pytest.mark.parametrize("interp, decim", [(2, 5), (2, 3), (24, 25), (10, 1), (1, 1), (3, 2)])
def test_the_resamplers_default_taps(interp, decim):
    block = grfilter.rational_resampler_ccc(interpolation=interp, decimation=decim, taps=[], fractional_bw=0)
    expected = np.real(np.array(block.taps(), dtype=np.complex128))
    _same(nf.design_resampler_filter(interp, decim, 0), expected)


def test_a_kaiser_window_matches():
    got = nf.window(nf.WIN_KAISER, 101, 7.0)
    expected = np.array(grwindow.build(grwindow.WIN_KAISER, 101, 7.0), dtype=np.float64)
    assert np.max(np.abs(got - expected)) < 1e-6
