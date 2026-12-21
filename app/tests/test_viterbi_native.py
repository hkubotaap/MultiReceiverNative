# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""viterbi.decode in C (core/rf/chanbank/viterbi.c) gives exactly the NumPy decode's bits and error count."""
import numpy as np
import pytest

from core.protocol import viterbi
from core.protocol.pich import PICH_RESERVE_BITS, TCH_CODED_ORDER


def _native():
    if viterbi._native_library() is None:
        pytest.skip("chanbank.dll without vt_decode")


def _numpy_decode(monkeypatch, *args, **kwargs):
    with monkeypatch.context() as patch:
        patch.setattr(viterbi, "_native_library", lambda: None)
        return viterbi.decode(*args, **kwargs)


def _punctured(values, rng):
    """A PICH-like soft input: the code's depuncture pattern zeroes every fourth value."""
    out = np.zeros(192)
    for position, index in enumerate(TCH_CODED_ORDER):
        out[position] = 0.0 if index is None else values[index]
    return out


CASES = []
for seed in range(60):
    rng = np.random.default_rng(seed)
    kind = seed % 6
    if kind == 0:        # gaussian soft values, PICH shape
        values = _punctured(rng.normal(0, 1.5, 144), rng); steps, info, zero = 96, 92, ()
    elif kind == 1:      # +-1 / +-3 levels: many exact ties between paths
        values = _punctured(rng.choice([-3.0, -1.0, 1.0, 3.0], 144), rng); steps, info, zero = 96, 92, ()
    elif kind == 2:      # reserve bits known zero, as the sync-burst retry
        values = _punctured(rng.normal(0, 2.0, 144), rng); steps, info, zero = 96, 92, PICH_RESERVE_BITS
    elif kind == 3:      # a short code (SACCH-like) with mixed zeros
        values = rng.choice([-2.0, -1.0, 0.0, 1.0, 2.0], 72); steps, info, zero = 36, 30, ()
    elif kind == 4:      # all zeros: every path ties
        values = np.zeros(192); steps, info, zero = 96, 92, ()
    else:                # a clean codeword plus noise
        values = _punctured(np.where(rng.integers(0, 2, 144) == 1, 1.0, -1.0) * rng.uniform(0.2, 3.0, 144), rng)
        steps, info, zero = 96, 92, PICH_RESERVE_BITS if seed % 2 else ()
    CASES.append((values, steps, info, zero))


def test_the_c_decode_matches_numpy_on_many_inputs(monkeypatch):
    _native()
    for index, (values, steps, info, zero) in enumerate(CASES):
        got = viterbi.decode(values, steps, info, zero)
        expected = _numpy_decode(monkeypatch, values, steps, info, zero)
        assert got == expected, index
        assert isinstance(got[0], list) and all(type(bit) is int for bit in got[0]) and type(got[1]) is int


def test_the_native_path_is_really_taken(monkeypatch):
    _native()
    seen = []
    lib = viterbi._native_library()

    class Spy:
        def __getattr__(self, name):
            function = getattr(lib, name)
            return (lambda *a: seen.append(name) or function(*a)) if name == "vt_decode" else function

    monkeypatch.setattr(viterbi, "_native_library", lambda: Spy())
    viterbi.decode(CASES[0][0], 96, 92)
    assert seen == ["vt_decode"]


def test_a_step_count_the_c_side_declines_falls_back_to_numpy():
    _native()
    values = np.random.default_rng(1).normal(0, 1, 2 * 300)
    bits, errors = viterbi.decode(values, 300, 290)       # more steps than the C trellis buffer holds
    assert len(bits) == 290 and errors >= 0


def test_decode_without_the_library_is_the_numpy_decode(monkeypatch):
    monkeypatch.setattr(viterbi, "_native_library", lambda: None)
    bits, errors = viterbi.decode(CASES[0][0], 96, 92)
    assert len(bits) == 92 and errors >= 0


def test_pich_and_sacch_decodes_agree(monkeypatch):
    """The users of decode(): the PICH of a sync burst and a SACCH."""
    _native()
    from core.protocol.pich import decode_pich
    from core.protocol.sacch import decode_sacch
    rng = np.random.default_rng(9)
    for _ in range(40):
        soft = rng.normal(0, 1.5, 144)
        bits = "".join("1" if v < 0 else "0" for v in soft)
        got = decode_pich(bits, soft)
        with monkeypatch.context() as patch:
            patch.setattr(viterbi, "_native_library", lambda: None)
            expected = decode_pich(bits, soft)
        assert got == expected
    sacch_soft = rng.normal(0, 1.5, 60)
    sacch_bits = "".join("1" if v < 0 else "0" for v in sacch_soft)
    got = decode_sacch(sacch_bits, sacch_soft)
    with monkeypatch.context() as patch:
        patch.setattr(viterbi, "_native_library", lambda: None)
        assert got == decode_sacch(sacch_bits, sacch_soft)
