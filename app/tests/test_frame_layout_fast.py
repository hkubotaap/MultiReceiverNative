# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""quantize_float_symbols and symbols_to_binary_string against their original forms."""
import numpy as np

from core.protocol import frame_layout


def _quantize_original(raw_symbols):
    raw_array = np.asarray(raw_symbols, dtype=np.float32)
    symbols = np.zeros(raw_array.shape, dtype=np.int8)
    symbols[raw_array > 2.0] = 3
    symbols[(raw_array > 0.0) & (raw_array <= 2.0)] = 1
    symbols[(raw_array > -2.0) & (raw_array <= 0.0)] = -1
    symbols[raw_array <= -2.0] = -3
    return symbols


def _binary_original(symbols):
    mapped = frame_layout.symbols_to_bit_values(symbols)
    return "".join(f"{value:02b}" for value in mapped)


def test_quantize_matches_the_original():
    rng = np.random.default_rng(1)
    edges = np.array([0.0, -0.0, 2.0, -2.0, np.nextafter(np.float32(2), np.float32(3)), np.nextafter(np.float32(-2), 0),
                      np.nan, np.inf, -np.inf, 1e-45, -1e-45, 3.0, -3.0], np.float64)
    for case in range(3000):
        n = int(rng.integers(0, 400))
        values = rng.choice(edges, n) if case % 2 else rng.normal(0, 2.5, n)
        for raw in (values, values.astype(np.float32), list(values), values.reshape(-1, 1) if n else values):
            new, old = frame_layout.quantize_float_symbols(raw), _quantize_original(raw)
            assert new.dtype == old.dtype == np.int8 and new.shape == old.shape and np.array_equal(new, old)
    assert frame_layout.quantize_float_symbols(np.float32(np.nan)) == _quantize_original(np.float32(np.nan))
    assert frame_layout.quantize_float_symbols(2.5) == _quantize_original(2.5)


def test_binary_string_matches_the_original():
    rng = np.random.default_rng(2)
    for case in range(3000):
        n = int(rng.integers(0, 300))
        symbols = rng.choice(np.array([-3, -1, 1, 3, 0, 2, -2, 5], np.int8), n)
        for given in (symbols, list(symbols), symbols.astype(np.int64)):
            assert frame_layout.symbols_to_binary_string(given) == _binary_original(given)
