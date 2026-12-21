# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""AMBE soft-decision block decoding in C (chanbank.dll ambe_soft.c) against core/protocol/ambe_soft.py.

The receiver's soft values are multiples of 1/16, so every codeword score is an exact sum: the C code (integer
Walsh-Hadamard scores) must choose the same codewords and write the same block as the NumPy code, ties
included. Values that are not multiples of 1/16 are refused (-1)."""
import ctypes

import numpy as np
import pytest

from core.protocol import ambe_soft
from core.rf import channel_bank

pytestmark = pytest.mark.skipif(not channel_bank.available(), reason="chanbank library not built")


def native():
    lib = channel_bank.load_library()
    if not hasattr(lib, "as_soft_block"):
        pytest.skip("chanbank.dll without as_soft_block")
    lib.as_soft_block.argtypes = [ctypes.c_void_p] * 4
    lib.as_soft_block.restype = ctypes.c_int
    return lib


def decode(lib, hard, soft):
    soft = np.ascontiguousarray(soft, dtype=np.float32)
    hard_buffer = ctypes.create_string_buffer(bytes(hard), 9)
    out = ctypes.create_string_buffer(9)
    errors = (ctypes.c_int * 2)()
    rc = lib.as_soft_block(ctypes.addressof(hard_buffer), soft.ctypes.data, ctypes.addressof(out), ctypes.addressof(errors))
    return None if rc else ambe_soft.SoftBlock(out.raw, errors[0], errors[1])


def test_c_matches_numpy_on_receiver_values():
    lib = native()
    rng = np.random.default_rng(5)
    for case in range(20000):
        hard = rng.integers(0, 256, 9, dtype=np.uint8).tobytes()
        kind = case % 4
        if kind == 0:     # soft symbols / 16 and 2 - |v|: what soft_bit_values makes
            symbols = rng.integers(-127, 128, 36).astype(np.float32) / 16
            soft = np.stack((symbols, 2.0 - np.abs(symbols)), axis=1).reshape(-1)
        elif kind == 1:   # hard decisions only: many exact ties
            symbols = rng.choice([-3.0, -1.0, 1.0, 3.0], 36)
            soft = np.stack((symbols, 2.0 - np.abs(symbols)), axis=1).reshape(-1)
        elif kind == 2:
            soft = rng.integers(-2, 3, 72) / 16
        else:
            soft = np.zeros(72)
        soft = soft.astype(np.float32)
        assert decode(lib, hard, soft) == ambe_soft.soft_decode_block(hard, soft), case


def test_values_off_the_sixteenth_grid_are_refused():
    lib = native()
    soft = np.full(72, 0.5, np.float32)
    soft[7] = 0.1
    assert decode(lib, bytes(9), soft) is None
    soft[7] = np.nan
    assert decode(lib, bytes(9), soft) is None
