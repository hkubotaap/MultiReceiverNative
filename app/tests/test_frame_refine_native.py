# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""フレームの切り出し直しの C 版 (core/rf/chanbank/frame_refine.c) gives refine_frame's result."""
import numpy as np
import pytest

from core.rf import frame_refine, native
from core.rf.frame_refine import FRAME, SYNC_WORD, native_refine, refine_frame

SPS = 62500 / 2400


def _native():
    try:
        refine = native_refine(native.load_library())
    except OSError:
        refine = None
    if refine is None:
        pytest.skip("chanbank.dll without fr_refine")
    return refine


def _waveform(symbols, start, length, sps=SPS):
    n = np.arange(length, dtype=np.float64)
    out = np.zeros(length)
    for k, value in enumerate(symbols):
        t = (n - start - k * sps) / sps
        near = np.abs(t) < 12
        tt = t[near]
        with np.errstate(divide="ignore", invalid="ignore"):
            rc = np.sinc(tt) * np.cos(np.pi * 0.2 * tt) / (1 - (0.4 * tt) ** 2)
        rc[~np.isfinite(rc)] = np.pi / 4 * np.sinc(1 / 0.4)
        out[near] += value * rc
    return out


def _case(seed):
    """A float32 ring tail like the bank's: a frame at a random level, gain, timing and noise."""
    rng = np.random.default_rng(seed)
    inverted = bool(rng.integers(2))
    truth = np.concatenate((SYNC_WORD, rng.choice([-3.0, -1.0, 1.0, 3.0], FRAME - len(SYNC_WORD))))
    truth = truth * (-1 if inverted else 1)
    start = rng.uniform(5, 60) * SPS
    clean = _waveform(truth, start, int((FRAME + 70) * SPS))
    noise = rng.choice([0.02, 0.2, 0.6, 1.5])
    tail = rng.uniform(-1, 1) + rng.uniform(0.3, 1.6) * clean + rng.normal(0, noise, len(clean))
    guess = start + rng.uniform(-2.5, 2.5) * SPS
    gain = float(rng.choice([1.0, 1.0, 5.0])) if noise < 1 else 1.0
    return tail.astype(np.float32) / gain, guess, gain, inverted


def test_the_c_version_matches_numpy_on_random_frames():
    refine = _native()
    found = differ = 0
    for seed in range(400):
        tail, guess, gain, inverted = _case(seed)
        expected = refine_frame(tail, guess, SPS, gain, inverted)
        got = refine(tail, guess, SPS, gain, inverted)
        assert (expected is None) == (got is None), seed
        if expected is None:
            continue
        found += 1
        assert got.dtype == np.float32 and got.shape == (FRAME,)
        if not np.allclose(got, expected, atol=1e-4):
            differ += 1   # a near-tie between two candidate starts may go the other way
    assert found > 300 and differ <= 2, (found, differ)


@pytest.mark.parametrize("args", [
    (np.zeros(int(100 * SPS), np.float32), 0.0),            # shorter than a frame
    (np.zeros(int(300 * SPS), np.float32), 20 * SPS),       # silence: no usable gain
    (np.ones(int(300 * SPS), np.float32), -500 * SPS),      # every start outside the tail
])
def test_the_c_version_gives_nothing_where_numpy_does(args):
    refine = _native()
    assert refine_frame(*args, SPS) is None and refine(*args, SPS) is None


def test_the_receiver_uses_the_c_version(monkeypatch):
    refine = _native()
    used = []
    monkeypatch.setattr(frame_refine, "native_refine", lambda lib: lambda *a: used.append(a) or refine(*a))

    class Dsp:
        sps = SPS

        def pending(self, index):
            return 10

        def lookback_tail(self, index, samples):
            return np.zeros(samples, np.float32)

    assert frame_refine.make_source(Dsp(), 1.0)(0, 300, False) is None
    assert used
