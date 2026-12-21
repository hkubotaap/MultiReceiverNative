# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""局部発振器の位置 (LO offset): shift the band back after tuning the SDR off centre.

With ``lo_offset`` the SDR is tuned that far above the band centre
(core.rf.backend_config.resolve_lo_offset puts it in the channelizer's guard
bins), so a signal at centre + f arrives at f - lo_offset. A rotator at the
SDR's own rate, in front of the first resampler, moves it back to f: from the
resampler on (IQ recording, DC correction, channelizer, spectrum, DQPSK) the
stream is centred on the band exactly as with the LO at the centre, and the
LO's noise skirt sits at +lo_offset, in bins no channel uses.
"""
import math


def phase_increment(lo_offset_hz, sample_rate):
    """Radians per sample that move a signal at -lo_offset_hz back to 0 Hz."""
    return 2.0 * math.pi * float(lo_offset_hz) / float(sample_rate)


def connect_shifted(tb, source, destination, lo_offset_hz, sample_rate):
    """Connect ``source`` to ``destination`` through a rotator for ``lo_offset_hz``.

    Returns the rotator, or None (a direct connection) when the offset is 0.
    """
    if not lo_offset_hz:
        tb.connect((source, 0), (destination, 0))
        return None
    from core.rf.gr_compat import blocks
    rotator = blocks.rotator_cc(phase_increment(lo_offset_hz, sample_rate))
    tb.connect((source, 0), (rotator, 0), (destination, 0))
    return rotator
