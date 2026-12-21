# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Per-channel power from the wideband spectrum, and which channels carry a signal.

Shared by the DQPSK all-channel watch (core.rf.dqpsk_scan) and the unknown-
signal marker (core.rf.unknown_signals): both look for channels well above the
raster's noise floor, ignoring a strong station's spill into its neighbours.
"""
import numpy as np

CHANNEL_HALF_WIDTH_HZ = 2400.0   # power is measured over the central ±2.4 kHz
CANDIDATE_DB = 8.0               # above the raster's median channel power
# A strong station spills into the next channels (live check: ±1-2 ch above the
# threshold); a channel this far below a neighbour within NEIGHBOUR_CHANNELS is not one.
NEIGHBOUR_CHANNELS = 2
NEIGHBOUR_DB = 10.0


def channel_powers(db, sample_rate, offsets_hz, half_width_hz=CHANNEL_HALF_WIDTH_HZ):
    """Mean power (dB) of each channel from a DC-centred spectrum in dB."""
    db = np.asarray(db, dtype=np.float64)
    size = len(db)
    bin_hz = sample_rate / size
    half = max(1, int(round(half_width_hz / bin_hz)))
    linear = 10 ** (db / 10)
    powers = []
    for offset in offsets_hz:
        centre = size // 2 + int(round(offset / bin_hz))
        lo, hi = max(0, centre - half), min(size, centre + half + 1)
        powers.append(10 * np.log10(np.mean(linear[lo:hi])) if hi > lo else -np.inf)
    return np.asarray(powers)


def loud_channels(powers, candidate_db=CANDIDATE_DB):
    """(mask of channels carrying a signal, noise floor in dB)."""
    powers = np.asarray(powers, dtype=np.float64)
    floor = float(np.median(powers)) if len(powers) else 0.0
    loud = powers > floor + candidate_db
    for channel in np.flatnonzero(loud):
        lo, hi = max(0, channel - NEIGHBOUR_CHANNELS), min(len(powers), channel + NEIGHBOUR_CHANNELS + 1)
        if powers[channel] < np.max(powers[lo:hi]) - NEIGHBOUR_DB:
            loud[channel] = False   # spill-over from a stronger neighbour
    return loud, floor
