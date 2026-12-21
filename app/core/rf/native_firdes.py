# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""GNU Radio's firdes low-pass designs and the rational resampler's default taps, without GNU Radio.

The receiver's filters (the channelizer's prototype filter, the per-channel pre-filter, the DQPSK
branches' low-pass, the resamplers' default taps) were designed by gr::filter::firdes. These are the
same windowed-sinc designs with the same tap counts; tests/test_native_firdes.py checks them against
GNU Radio's own for the receiver's settings.
"""
import math

import numpy as np

# gr::fft::window::win_type
WIN_HAMMING = 0
WIN_HANN = 1
WIN_BLACKMAN = 2
WIN_RECTANGULAR = 3
WIN_KAISER = 4
WIN_BLACKMAN_HARRIS = 5
WIN_BARTLETT = 6
WIN_FLATTOP = 7

# The stop-band attenuation firdes::low_pass counts its taps from. Only the windows checked against GNU
# Radio's own designs are here (Kaiser is computed from beta): Hann and Blackman-Harris differ by two taps.
_MAX_ATTENUATION = {WIN_HAMMING: 53.0, WIN_BLACKMAN: 74.0}


def window(kind, ntaps, beta=6.76):
    """gr::fft::window::build as float32 (GNU Radio keeps the window in float before the product)."""
    n = np.arange(ntaps, dtype=np.float64)
    m = ntaps - 1
    if m == 0:
        return np.ones(1, dtype=np.float32)
    if kind == WIN_HAMMING:
        w = 0.54 - 0.46 * np.cos(2 * np.pi * n / m)
    elif kind == WIN_HANN:
        w = 0.5 - 0.5 * np.cos(2 * np.pi * n / m)
    elif kind == WIN_BLACKMAN:
        w = 0.42 - 0.5 * np.cos(2 * np.pi * n / m) + 0.08 * np.cos(4 * np.pi * n / m)
    elif kind == WIN_BLACKMAN_HARRIS:
        w = (0.35875 - 0.48829 * np.cos(2 * np.pi * n / m) + 0.14128 * np.cos(4 * np.pi * n / m)
             - 0.01168 * np.cos(6 * np.pi * n / m))
    elif kind == WIN_KAISER:
        w = np.kaiser(ntaps, beta)
    elif kind == WIN_RECTANGULAR:
        w = np.ones(ntaps)
    else:
        raise ValueError(f"window type {kind} is not implemented")
    return w.astype(np.float32)


def _max_attenuation(kind, beta):
    if kind == WIN_KAISER:
        return beta / 0.1102 + 8.7
    if kind not in _MAX_ATTENUATION:
        raise ValueError(f"firdes low_pass with window type {kind} is not reproduced here (not checked against "
                         "GNU Radio); low_pass_2 takes any window")
    return _MAX_ATTENUATION[kind]


def _sinc_taps(gain, sampling_freq, cutoff_freq, ntaps, w):
    m = (ntaps - 1) // 2
    w0t = 2 * math.pi * cutoff_freq / sampling_freq
    n = np.arange(-m, m + 1, dtype=np.float64)
    ideal = np.empty(ntaps, dtype=np.float64)
    nonzero = n != 0
    ideal[~nonzero] = w0t / math.pi
    ideal[nonzero] = np.sin(n[nonzero] * w0t) / (n[nonzero] * math.pi)
    taps = ideal * w.astype(np.float64)
    fmax = taps[m] + 2.0 * np.sum(taps[m + 1:])        # the gain at zero frequency
    return (taps * (gain / fmax)).astype(np.float32)


def low_pass(gain, sampling_freq, cutoff_freq, transition_width, window_type=WIN_HAMMING, beta=6.76):
    """gr::filter::firdes::low_pass."""
    delta_f = transition_width / sampling_freq
    ntaps = int(_max_attenuation(window_type, beta) / (22.0 * delta_f) + 1)
    if ntaps % 2 == 0:
        ntaps += 1
    return _sinc_taps(gain, sampling_freq, cutoff_freq, ntaps, window(window_type, ntaps, beta))


def low_pass_2(gain, sampling_freq, cutoff_freq, transition_width, attenuation_db,
               window_type=WIN_HAMMING, beta=6.76):
    """gr::filter::firdes::low_pass_2: the tap count from the stop-band attenuation (Windes)."""
    ntaps = int(attenuation_db * sampling_freq / (22.0 * transition_width))
    if ntaps % 2 == 0:
        ntaps += 1
    return _sinc_taps(gain, sampling_freq, cutoff_freq, ntaps, window(window_type, ntaps, beta))


def pad_to_multiple(taps, interpolation):
    """rational_resampler_ccc appends zeros until the tap count is a multiple of the interpolation."""
    taps = np.asarray(taps, dtype=np.float32)
    extra = (-len(taps)) % int(interpolation)
    return np.concatenate((taps, np.zeros(extra, np.float32))) if extra else taps


def design_resampler_filter(interpolation, decimation, fractional_bw):
    """The taps rational_resampler_ccc designs when none are given (gnuradio.filter.pfb), as the block holds them."""
    if fractional_bw >= 0.5 or fractional_bw <= 0:
        fractional_bw = 0.4
    halfband = 0.5
    rate = float(interpolation) / float(decimation)
    if rate >= 1.0:
        trans_width = halfband - fractional_bw
        mid_transition_band = halfband - trans_width / 2.0
    else:
        trans_width = rate * (halfband - fractional_bw)
        mid_transition_band = rate * halfband - trans_width / 2.0
    return pad_to_multiple(low_pass(interpolation, interpolation, mid_transition_band, trans_width, WIN_KAISER, 7.0),
                           interpolation)
