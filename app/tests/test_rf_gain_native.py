# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The auto gain's decisions in C (core/rf/chanbank/rf_gain.c) against core/rf/auto_gain.py.

AutoGainController (with FastRestore, the call hold, the ceiling, fast clip cuts and resets) and CallActivity
run on the same random sequences; every return value, gain, decision and counter must agree."""
import ctypes
import math

import numpy as np
import pytest

from core.rf import native
from core.rf.auto_gain import DECISIONS, AutoGainController, CallActivity
from core.rf.hackrf_gain import HackRFAutoGainController, HackRFGains


class Restore(ctypes.Structure):
    _fields_ = [("saved", ctypes.c_double), ("has_saved", ctypes.c_int), ("calm", ctypes.c_int),
                ("block", ctypes.c_int), ("watch", ctypes.c_int)]


class Controller(ctypes.Structure):
    _fields_ = [("minimum_db", ctypes.c_double), ("maximum_db", ctypes.c_double), ("range_max_db", ctypes.c_double),
                ("gain_db", ctypes.c_double), ("quiet_windows", ctypes.c_int), ("hot_windows", ctypes.c_int),
                ("call_hold", ctypes.c_int), ("decision", ctypes.c_int), ("restore", Restore)]


class Activity(ctypes.Structure):
    _fields_ = [("last", ctypes.c_longlong * 512), ("count", ctypes.c_int), ("has_last", ctypes.c_int),
                ("tail", ctypes.c_int), ("last_at", ctypes.c_double)]


@pytest.fixture(scope="module")
def lib():
    try:
        library = native.load_library()
    except OSError:
        library = None
    if library is None or not hasattr(library, "ag_update"):
        pytest.skip("chanbank.dll without rf_gain.c")
    vp = ctypes.c_void_p
    library.ag_init.argtypes = [vp, ctypes.c_double, ctypes.c_double, ctypes.c_double]
    library.ag_set_ceiling.argtypes = [vp, ctypes.c_int, ctypes.c_double]
    library.ag_reset.argtypes = [vp, ctypes.c_double]
    library.ag_fast_clip.argtypes = [vp, vp]
    library.ag_update.argtypes = [vp, ctypes.c_double, ctypes.c_double, ctypes.c_int, vp]
    library.ca_update.argtypes = [vp, vp, ctypes.c_int, ctypes.c_double, vp]
    return library


def state(c):
    return (c.gain_db, None if c.decision < 0 else DECISIONS[c.decision], c.quiet_windows, c.maximum_db,
            c.restore.saved if c.restore.has_saved else None, bool(c.call_hold))


def python_state(p):
    return (p.gain_db, p.decision, p.quiet_windows, p.maximum_db, p.restore_target_db, p.call_hold)


@pytest.mark.parametrize("seed", range(8))
def test_auto_gain_controller(lib, seed):
    rng = np.random.default_rng(seed)
    start, top = float(rng.choice([0.0, 20.7, 49.6])), float(rng.choice([49.6, 55.0]))
    python, c = AutoGainController(start, 0.0, top), Controller()
    lib.ag_init(ctypes.byref(c), start, 0.0, top)
    out = ctypes.c_double()
    for step in range(3000):
        action = rng.random()
        if action < 0.02:
            ceiling = None if rng.random() < 0.3 else float(rng.choice([0.0, -1.0, math.nan, 30.0, 45.5, 80.0]))
            python.set_ceiling(ceiling)
            lib.ag_set_ceiling(ctypes.byref(c), int(ceiling is not None), 0.0 if ceiling is None else ceiling)
        elif action < 0.03:
            gain = float(rng.uniform(-5, 70))
            python.reset(gain)
            lib.ag_reset(ctypes.byref(c), gain)
        elif action < 0.05:
            python.call_hold = c.call_hold = bool(rng.integers(2))
        elif action < 0.09:
            expected = python.fast_clip()
            got = lib.ag_fast_clip(ctypes.byref(c), ctypes.byref(out))
            assert (out.value if got else None) == expected, step
        else:
            rms = float(rng.choice([rng.uniform(-60, -10), -18.0, -36.0, -24.0, math.nan, math.inf]))
            clip = float(rng.choice([0.0, 0.0, 0.0, 0.0005, 0.001, 0.02, -0.1, 1.5]))
            call = bool(rng.integers(2))
            expected = python.update(rms, clip, call_active=call)
            got = lib.ag_update(ctypes.byref(c), rms, clip, int(call), ctypes.byref(out))
            assert (out.value if got else None) == expected, step
        assert state(c) == python_state(python), step


@pytest.mark.parametrize("seed", range(4))
def test_call_activity(lib, seed):
    rng = np.random.default_rng(seed)
    python, c = CallActivity(), Activity()
    counts = np.zeros(97, dtype=np.int64)
    now = 100.0
    for step in range(2000):
        now += float(rng.choice([1.0, 1.0, 0.5, 0.0, -0.2, 3.0]))
        if rng.random() < 0.01:
            counts[:] = 0                                   # a band switch
        busy = rng.integers(0, 97, int(rng.integers(0, 3)))
        counts[busy] += rng.integers(0, 14, len(busy))
        counted = None if rng.random() < 0.5 else set(rng.integers(0, 97, 10).tolist())
        mask = None if counted is None else np.array([i in counted for i in range(97)], dtype=np.uint8)
        data = np.ascontiguousarray(counts)
        got = lib.ca_update(ctypes.byref(c), data.ctypes.data, 97, now, None if mask is None else mask.ctypes.data)
        assert bool(got) == python.update(counts.tolist(), now, counted), step


class HGains(ctypes.Structure):
    _fields_ = [("lna", ctypes.c_int), ("vga", ctypes.c_int), ("amp", ctypes.c_int)]


class HRestore(ctypes.Structure):
    _fields_ = [("saved", HGains), ("has_saved", ctypes.c_int), ("calm", ctypes.c_int), ("block", ctypes.c_int), ("watch", ctypes.c_int)]


class HController(ctypes.Structure):
    _fields_ = [("gains", HGains), ("quiet_windows", ctypes.c_int), ("amp_cooldown", ctypes.c_int), ("decision", ctypes.c_int), ("restore", HRestore)]


def hackrf_lib(lib):
    if not hasattr(lib, "hg_update"):
        pytest.skip("chanbank.dll without the HackRF controller")
    lib.hg_total_db.restype = ctypes.c_double
    lib.hg_total_db.argtypes = [HGains]
    lib.hg_from_total.restype = HGains
    lib.hg_from_total.argtypes = [ctypes.c_double, ctypes.c_int]
    lib.hg_init.argtypes = [ctypes.c_void_p, HGains]
    lib.hg_reset.argtypes = [ctypes.c_void_p, HGains, ctypes.c_int]
    lib.hg_update.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_void_p]
    return lib


def as_tuple(g):
    return (g.lna, g.vga, bool(g.amp))


def test_hackrf_from_total(lib):
    hackrf_lib(lib)
    for amp in (False, True):
        for total in [x * 0.5 - 20 for x in range(0, 330)]:
            expected = HackRFGains.from_total(total, amp)
            assert as_tuple(lib.hg_from_total(total, int(amp))) == (expected.lna, expected.vga, expected.amp), (total, amp)


@pytest.mark.parametrize("seed", range(8))
def test_hackrf_controller(lib, seed):
    hackrf_lib(lib)
    rng = np.random.default_rng(100 + seed)
    start = HackRFGains.from_total(float(rng.choice([20.0, 60.0, 90.0, 102.0])), bool(rng.integers(2)))
    python, c = HackRFAutoGainController(start), HController()
    lib.hg_init(ctypes.byref(c), HGains(start.lna, start.vga, int(start.amp)))
    out = HGains()
    for step in range(4000):
        action = rng.random()
        if action < 0.03:
            gains = HackRFGains(int(rng.choice(range(0, 41, 8))), int(rng.choice(range(0, 63, 2))), bool(rng.integers(2)))
            cooldown = bool(rng.integers(2))
            python.reset(gains, reset_cooldown=cooldown)
            lib.hg_reset(ctypes.byref(c), HGains(gains.lna, gains.vga, int(gains.amp)), int(cooldown))
        else:
            rms = float(rng.choice([rng.uniform(-60, -10), -18.0, -36.0, -24.0, math.nan, math.inf]))
            clip = float(rng.choice([0.0, 0.0, 0.0, 0.0005, 0.001, 0.02, -0.1, 1.5]))
            expected = python.update(rms, clip)
            got = lib.hg_update(ctypes.byref(c), rms, clip, ctypes.byref(out))
            assert (as_tuple(out) if got else None) == (None if expected is None else (expected.lna, expected.vga, expected.amp)), step
            if got:   # the backend resets with the read-back gains after every write
                python.reset(python.gains)
                lib.hg_reset(ctypes.byref(c), c.gains, 0)
        assert as_tuple(c.gains) == (python.gains.lna, python.gains.vga, python.gains.amp), step
        assert (None if c.decision < 0 else DECISIONS[c.decision]) == python.decision, step
        assert c.quiet_windows == python.quiet_windows, step
        assert (c.restore.saved.lna + c.restore.saved.vga + (11 if c.restore.saved.amp else 0) if c.restore.has_saved else None) == python.restore_target_db, step
