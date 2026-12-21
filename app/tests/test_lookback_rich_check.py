# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The sync-burst search's quick RICH check says what the full decode says (core/rf/sync_lookback.py)."""
import numpy as np

from core.protocol.dewhiten import dewhiten
from core.protocol.frame_layout import parse_frame_symbols, quantize_float_symbols
from core.protocol.rich import decode_rich
from core.rf import sync_lookback


def _full(frame):
    rich = decode_rich(parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))["RICH"])
    return rich.get("F") == 0 and bool(rich.get("Parity_OK"))


def test_quick_rich_check_matches_the_full_decode():
    rng = np.random.default_rng(3)
    levels = np.array([-3, -1, 1, 3, 0, -0.0, 2.0, -2.0, 1e-30, -1e-30, np.nan, np.inf, -np.inf], np.float32)
    seen = set()
    for case in range(20000):
        if case % 3 == 0:
            frame = rng.choice(levels, 192).astype(np.float32)
        else:
            frame = (rng.choice([-3.0, -1.0, 1.0, 3.0], 192) + rng.normal(0, case % 5 * 0.4, 192)).astype(np.float32)
        expected = _full(frame)
        assert sync_lookback._rich_says_sync_burst(frame) == expected, frame[10:18]
        assert (sync_lookback._sync_burst_rich(frame) is not None) == expected
        seen.add(expected)
    assert seen == {True, False}


def test_every_rich_pattern():
    """All 4^8 RICH symbol patterns (and NaN in each place) against the full decode."""
    frame = np.ones(192, np.float32)
    values = np.array([-3.0, -1.0, 1.0, 3.0], np.float32)
    for code in range(4 ** 8):
        for i in range(8):
            frame[10 + i] = values[(code >> (2 * i)) & 3]
        assert sync_lookback._rich_says_sync_burst(frame) == _full(frame)
    for i in range(8):
        frame[10:18] = values[i % 4]
        frame[10 + i] = np.nan
        assert sync_lookback._rich_says_sync_burst(frame) == _full(frame)
