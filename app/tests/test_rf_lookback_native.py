# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C call-head search (core/rf/chanbank/rf_lookback.c) against core/rf/sync_lookback.py.

find_sync_burst (with the voice-extrapolated slot and what the combiner gets of the diagnostics), BurstCombiner
and synth_sync_burst, function by function on synthetic matched-filter rings and noisy PICH soft bits. The whole
correlator is compared on real captures in test_rf_correlator.py."""
import ctypes

import numpy as np
import pytest

from core.protocol.pich import encode_coded_tch
from core.rf import native, sync_lookback
from core.rf.sync_lookback import BurstCombiner, FRAME, SYNC_WORD, synth_sync_burst
from test_sync_lookback_native import SPS, _ring


@pytest.fixture(scope="module")
def lib():
    try:
        library = native.load_library()
    except OSError:
        library = None
    if library is None or not hasattr(library, "lb_test_find"):
        pytest.skip("chanbank.dll without the C call-head search")
    vp = ctypes.c_void_p
    library.lb_test_find.argtypes = [vp, ctypes.c_int, ctypes.c_double, ctypes.c_double, vp, vp, vp, vp, vp, vp, vp]
    library.lb_test_combiner.restype = vp
    library.lb_test_combiner.argtypes = [ctypes.c_int]
    library.lb_test_combiner_free.argtypes = [vp]
    library.lb_test_learn.argtypes = [vp, ctypes.c_int, ctypes.c_char_p, ctypes.c_double]
    library.lb_test_combine.argtypes = [vp, ctypes.c_int, vp, ctypes.c_double, ctypes.c_double, vp]
    library.lb_test_synth.argtypes = [vp, ctypes.c_char_p, vp]
    return library


def c_find(lib, ring, gain):
    ring = np.ascontiguousarray(ring, np.float32)
    frame, start, csm = np.zeros(FRAME, np.float32), ctypes.c_longlong(), ctypes.create_string_buffer(16)
    has, values = ctypes.c_int(), np.zeros(2)
    diag_frame, tch1 = np.zeros(FRAME, np.float32), np.zeros(144)
    result = lib.lb_test_find(ring.ctypes.data, len(ring), SPS, gain, frame.ctypes.data, ctypes.byref(start), csm,
                              ctypes.byref(has), values.ctypes.data, diag_frame.ctypes.data, tch1.ctypes.data)
    assert result >= 0
    found = (frame, start.value, csm.value.decode()) if result else None
    diag = {"fit": values[0], "before_end_s": values[1], "frame": diag_frame, "tch1_soft": tch1} if has.value else {}
    return found, diag


def weak_ring(seed):
    """_ring with the burst weaker than the call (a radio's output still rising)."""
    ring, gain = _ring(seed, with_burst=bool(seed % 5))
    rng = np.random.default_rng(seed + 7)
    if seed % 3 == 0:
        ring = ring + rng.normal(0, float(rng.choice([0.6, 1.0, 1.4])), len(ring)).astype(np.float32)
    return ring, gain


@pytest.mark.parametrize("seed", range(40))
def test_find_sync_burst(lib, seed):
    ring, gain = weak_ring(seed)
    diagnostics = {"verbose": False}
    expected = sync_lookback.find_sync_burst(ring, SPS, gain, diagnostics)
    found, diag = c_find(lib, ring, gain)
    assert (found is None) == (expected is None)
    if expected is not None:
        np.testing.assert_array_equal(found[0], expected[0])
        assert found[1] == expected[1] and found[2] == str(expected[3]["CSM"])
    assert ("tch1_soft" in diagnostics) == bool(diag)
    if diag:
        assert diag["fit"] == diagnostics["fit"] and diag["before_end_s"] == diagnostics["before_end_s"]
        np.testing.assert_array_equal(diag["frame"], diagnostics["frame"])
        np.testing.assert_array_equal(diag["tch1_soft"], diagnostics["tch1_soft"])


def test_the_rings_reach_every_outcome(lib):
    outcomes = set()
    for seed in range(40):
        ring, gain = weak_ring(seed)
        diagnostics = {"verbose": False}
        found = sync_lookback.find_sync_burst(ring, SPS, gain, diagnostics)
        outcomes.add("found" if found is not None and "Extrapolated" not in found[3] else
                     "extrapolated" if found is not None else "diagnostics" if "tch1_soft" in diagnostics else "none")
    assert {"found", "diagnostics", "none"} <= outcomes, outcomes


def code_soft(rng, csm, level, noise):
    message = [int(b) for digit in csm for b in format(int(digit), "04b")] + [0] * 44
    code = np.frombuffer(encode_coded_tch(message).encode(), np.uint8) - 48
    return (1.0 - 2.0 * code) * level + rng.normal(0, noise, 144)


@pytest.mark.parametrize("seed", range(6))
def test_burst_combiner(lib, seed):
    rng = np.random.default_rng(seed)
    python, native_combiner = BurstCombiner(), lib.lb_test_combiner(3)
    fleet = [f"2015329{k:02d}" for k in rng.choice(100, 4, replace=False)]
    now, combined = 1000.0, 0
    try:
        for step in range(120):
            now += float(rng.choice([0.5, 3.0, 60.0, 700.0]))
            channel = int(rng.integers(0, 3))
            if rng.random() < 0.1:
                csm = fleet[rng.integers(0, len(fleet))]
                python.learn(channel, csm, now)
                lib.lb_test_learn(native_combiner, channel, csm.encode(), now)
                continue
            soft = np.ascontiguousarray(code_soft(rng, fleet[rng.integers(0, 2)], 1.0, float(rng.choice([1.2, 1.6, 2.2]))))
            fit = float(rng.choice([0.0, 4.2, 10.0, 15.9, 16.0, 18.5]))
            expected = python.combine(channel, soft, fit, now)
            out = ctypes.create_string_buffer(16)
            got = lib.lb_test_combine(native_combiner, channel, soft.ctypes.data, fit, now, out)
            assert (out.value.decode() if got else None) == expected, step
            combined += expected is not None
    finally:
        lib.lb_test_combiner_free(native_combiner)
    assert combined, "no burst combined: the noise is too strong for the test to mean anything"


def test_synth_sync_burst(lib):
    rng = np.random.default_rng(3)
    for _ in range(20):
        frame = np.concatenate((SYNC_WORD, rng.normal(0, 2, FRAME - len(SYNC_WORD)))).astype(np.float32)
        csm = str(int(rng.integers(10**8, 10**9)))
        out = np.zeros(FRAME, np.float32)
        lib.lb_test_synth(np.ascontiguousarray(frame).ctypes.data, csm.encode(), out.ctypes.data)
        np.testing.assert_array_equal(out, synth_sync_burst(frame, csm))
