# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""フレームの切り出し直し (frame re-extraction from the matched-filter ring).

The live chain reads each frame with the Gardner timing loop's sampling instants
and the long DC blocker's level, against fixed decision thresholds (0, +-2). On a
weak or off-frequency station the loop jitters and a residual DC/gain error moves
all four levels, so whole frames fail that a better sampling of the same samples
would read.

Every frame starts with the sync word, and the frame's position in the C channel
bank's matched-filter ring is known from the symbol count (cb_pending maps the
newest symbol to the ring). Each detected frame (and each flywheel slot) is
sampled again here:

1. every start within +-WINDOW_SYMBOLS of where the loop sampled it, at
   PHASES sampling phases per symbol, is scored by the sync word's fit after
   removing its own DC and gain (as the call-head search does);
2. the best TOP_CANDIDATES are read as whole frames and their DC and gain refined
   by least squares against the decided levels over all 192 symbols (the sync
   word's symbols are known, not decided);
3. the one with the smallest residual is the re-extracted frame.

It goes to the protocol service as a further candidate of a FRAME_FLAG_DUAL
packet next to the loop's own frame, and core/protocol/dual_select.py keeps the
one that decodes better (ties keep the loop's frame), so a re-extraction can only
replace a frame by one with a better RICH/CRC/correction result.

The live receiver runs the C version (native_refine); refine_frame stays the
reference and the fallback for a chanbank.dll built without it.
"""
import ctypes

import numpy as np

SYNC_WORD = np.array([-3.0, +1.0, -3.0, +3.0, -3.0, -3.0, +3.0, +3.0, -1.0, +3.0])
SYNC_ENERGY = float(SYNC_WORD @ SYNC_WORD)
FRAME = 192
LEVELS = np.array([-3.0, -1.0, 1.0, 3.0])
# Starts tried: +-3 symbols around the loop's sampling (its jitter and the
# ring mapping's rounding stay well inside), PHASES per symbol.
WINDOW_SYMBOLS = 3
PHASES = 16
# Sync-word gain accepted, as in core/rf/sync_lookback.py.
GAIN_RANGE = (0.4, 1.8)
TOP_CANDIDATES = 8
DD_ITERATIONS = 2
# The symbol sync's MMSE interpolator puts its output between taps 3 and 4: the
# last symbol it output lies sps - MMSE_CENTRE samples before the unconsumed
# filter outputs (measured on the C channel bank: 22.6 samples at sps 26.04).
MMSE_CENTRE = 3.5


def ring_position(tail_length, pending, sps, symbols_back):
    """Sample position, in a tail of the newest matched-filter outputs, of the symbol
    ``symbols_back`` symbols before the last one the symbol sync output (0 = that one).

    ``pending``: outputs after the last symbol (ChannelDsp.pending).
    """
    return tail_length - pending - (sps - MMSE_CENTRE) - symbols_back * sps


def tail_length(sps, symbols_back, pending):
    """Matched-filter outputs to read so a frame ``symbols_back`` symbols back fits with its search window."""
    return int(np.ceil((symbols_back + WINDOW_SYMBOLS + 2) * sps + pending + sps)) + 16


def refine_frame(tail, start, sps, symbol_gain=1.0, inverted=False):
    """Re-read the frame whose first (sync) symbol the loop sampled near ``start``.

    tail: matched-filter outputs (symbol sync input), oldest first.
    start: that symbol's sample position in ``tail`` (ring_position).
    symbol_gain: what the receiver multiplies the symbols by before the sync correlator.
    inverted: the frame's sync word is negated (RALCWI polarity).
    Returns the frame as 192 float32 symbols at +-1/+-3 (polarity kept), or None.
    """
    x = np.asarray(tail, dtype=np.float64) * float(symbol_gain)
    if len(x) < FRAME * sps:
        return None
    word = -SYNC_WORD if inverted else SYNC_WORD
    starts = start + np.arange(-WINDOW_SYMBOLS * PHASES, WINDOW_SYMBOLS * PHASES + 1) * (sps / PHASES)
    starts = starts[(starts >= 0) & (starts + (FRAME - 1) * sps <= len(x) - 1)]
    if not len(starts):
        return None
    grid = np.arange(len(x))

    # 1. sync-word fit of every start
    sync = np.interp(starts[:, None] + np.arange(len(word)) * sps, grid, x)
    dc = sync.mean(axis=1)                     # the sync word sums to zero
    centred = sync - dc[:, None]
    gain = centred @ word / SYNC_ENERGY
    with np.errstate(divide="ignore", invalid="ignore"):
        fit = np.sum((centred - gain[:, None] * word) ** 2, axis=1) / (gain * gain)
    ok = np.flatnonzero((gain >= GAIN_RANGE[0]) & (gain <= GAIN_RANGE[1]) & np.isfinite(fit))
    if not len(ok):
        return None
    best = ok[np.argsort(fit[ok])[:TOP_CANDIDATES]]

    # 2. whole frames: level (with a linear drift: the DC blocker still settles over
    # a call's first frames) and gain by least squares on the decided levels
    values = np.interp(starts[best, None] + np.arange(FRAME) * sps, grid, x)
    ramp = (np.arange(FRAME) - (FRAME - 1) / 2) / FRAME
    level = np.repeat(dc[best, None], FRAME, axis=1)
    scale = gain[best]
    for _ in range(DD_ITERATIONS):
        normalized = (values - level) / scale[:, None]
        decided = LEVELS[np.argmin(np.abs(normalized[:, :, None] - LEVELS), axis=2)]
        decided[:, :len(word)] = word
        design = np.stack((np.ones_like(decided), np.broadcast_to(ramp, decided.shape), decided), axis=2)
        normal = np.einsum("kni,knj->kij", design, design)
        coef = np.linalg.solve(normal, np.einsum("kni,kn->ki", design, values)[:, :, None])[:, :, 0]
        level = coef[:, :1] + coef[:, 1:2] * ramp
        scale = coef[:, 2]
    usable = (scale >= GAIN_RANGE[0]) & (scale <= GAIN_RANGE[1])
    if not np.any(usable):
        return None
    residual = np.mean((values - level - scale[:, None] * decided) ** 2, axis=1) / (scale * scale)
    residual[~usable] = np.inf

    # 3. the best fitting one
    pick = int(np.argmin(residual))
    return ((values[pick] - level[pick]) / scale[pick]).astype(np.float32)


def native_refine(lib):
    """refine_frame's C version (core/rf/chanbank/frame_refine.c) in ``lib``, or None.

    Same arguments and result. The NumPy version spends ~1 ms a frame in per-call
    overhead, ~0.5 core with 20 active stations on both demod chains.
    """
    function = getattr(lib, "fr_refine", None)
    if function is None:
        return None
    float_p = ctypes.POINTER(ctypes.c_float)

    def refine(tail, start, sps, symbol_gain=1.0, inverted=False):
        x = np.ascontiguousarray(tail, dtype=np.float32)
        out = np.empty(FRAME, dtype=np.float32)
        status = function(x.ctypes.data_as(float_p), len(x), float(start), float(sps), float(symbol_gain),
                          1 if inverted else 0, out.ctypes.data_as(float_p))
        if status < 0:
            raise np.linalg.LinAlgError("Singular matrix")
        return out if status else None
    return refine


def make_source(dsp, symbol_gain):
    """callable(channel index, symbols back, inverted) -> refined frame or None, over a
    ChannelDsp's lookback ring. Call between process calls (the ring is stable then)."""
    from core.rf.native import load_library
    try:
        refine = native_refine(load_library()) or refine_frame
    except OSError:
        refine = refine_frame

    def source(index, symbols_back, inverted):
        pending = dsp.pending(index)
        tail = dsp.lookback_tail(index, tail_length(dsp.sps, symbols_back, pending))
        if len(tail) < FRAME * dsp.sps:
            return None
        return refine(tail, ring_position(len(tail), pending, dsp.sps, symbols_back), dsp.sps,
                      symbol_gain, inverted)
    return source
