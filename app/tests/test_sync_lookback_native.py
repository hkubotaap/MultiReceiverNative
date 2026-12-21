# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""通話の頭の探索の C 版 (core/rf/chanbank/sync_lookback.c) finds what the NumPy version finds."""
import numpy as np
import pytest

from core.rf import native, sync_lookback
from core.rf.sync_lookback import FRAME, SYNC_WORD, synth_sync_burst

SPS = 62500 / 2400
RING_SYMBOLS = 6000          # 2.5 s of the bank's matched-filter ring


def _native():
    try:
        lib = native.load_library()
    except OSError:
        lib = None
    if lib is None or not hasattr(lib, "sl_candidates"):
        pytest.skip("chanbank.dll without sl_candidates")
    return lib


def _pulse_train(symbols, start, length, sps=SPS):
    """Nyquist (raised-cosine, rolloff 0.2) pulse train: the symbol at each symbol centre."""
    out = np.zeros(length)
    for k, value in enumerate(symbols):
        centre = start + k * sps
        lo, hi = max(0, int(centre - 12 * sps)), min(length, int(centre + 12 * sps) + 1)
        if lo >= hi:
            continue
        tt = (np.arange(lo, hi, dtype=np.float64) - centre) / sps
        with np.errstate(divide="ignore", invalid="ignore"):
            rc = np.sinc(tt) * np.cos(np.pi * 0.2 * tt) / (1 - (0.4 * tt) ** 2)
        rc[~np.isfinite(rc)] = np.pi / 4 * np.sinc(1 / 0.4)
        out[lo:hi] += value * rc
    return out


def _ring(seed, with_burst=True):
    """A matched-filter ring tail: noise, a sync burst (or not), then voice-like frames."""
    rng = np.random.default_rng(seed)
    noise_level = float(rng.choice([0.05, 0.3, 0.8, 1.6]))
    length = int(RING_SYMBOLS * SPS)
    lead = int(rng.integers(100, 2500))
    voice = lambda: np.concatenate((SYNC_WORD, rng.choice([-3.0, -1.0, 1.0, 3.0], FRAME - len(SYNC_WORD))))
    frames = []
    if with_burst:
        template = voice()
        frames.append(synth_sync_burst(template, str(int(rng.integers(10**8, 10**9)))).astype(np.float64))
    for _ in range(int(rng.integers(3, 12))):
        frames.append(voice())
    symbols = np.concatenate(frames)
    start = (lead + rng.uniform(0, 1)) * SPS
    keep = min(len(symbols), int((length - start) / SPS) - 5)
    clean = _pulse_train(symbols[:keep], start, length)
    ring = float(rng.uniform(-0.6, 0.6)) + float(rng.uniform(0.5, 1.7)) * clean
    ring = ring + rng.normal(0, noise_level, length)
    if rng.integers(2):
        ring = ring[::1] * 1.0
    return ring.astype(np.float32), float(rng.choice([1.0, 1.0, 2.0]))


def _numpy_and_native(ring, gain):
    x = np.asarray(ring, dtype=np.float64) * gain
    span = len(x) - 1 - 8
    return (sync_lookback._numpy_candidates(x, span, SPS), sync_lookback._native_candidates(x, span, SPS))


CANDIDATES_SEEN = []


@pytest.mark.parametrize("seed", range(10))
def test_the_c_candidates_are_the_numpy_candidates(seed):
    _native()
    ring, gain = _ring(seed, with_burst=bool(seed % 4))
    expected, got = _numpy_and_native(ring, gain)
    CANDIDATES_SEEN.append(len(expected))
    assert len(got) == len(expected)
    for e, g in zip(expected, got):
        assert (e[1], e[2]) == (g[1], g[2])                       # same phase and position, same order
        np.testing.assert_allclose([g[0], g[3], g[4]], [e[0], e[3], e[4]], rtol=1e-9, atol=1e-9)
        assert e[5] is not g[5]
    # The sampled rows are the same numbers (np.interp's formula).
    for e, g in zip(expected[::25], got[::25]):
        np.testing.assert_allclose(g[5][:FRAME], e[5][:FRAME], rtol=0, atol=0)


def test_the_rings_above_had_candidates_to_compare():
    assert len(CANDIDATES_SEEN) == 10 and sum(1 for n in CANDIDATES_SEEN if n) >= 6, CANDIDATES_SEEN


@pytest.mark.parametrize("seed", range(8))
def test_find_sync_burst_gives_the_same_result_with_either(seed, monkeypatch):
    _native()
    ring, gain = _ring(100 + seed, with_burst=True)
    with_c = sync_lookback.find_sync_burst(ring, SPS, gain, {"verbose": False})
    monkeypatch.setattr(sync_lookback, "_native_library", lambda: None)
    with_numpy = sync_lookback.find_sync_burst(ring, SPS, gain, {"verbose": False})
    assert (with_c is None) == (with_numpy is None)
    if with_c is not None:
        np.testing.assert_array_equal(with_c[0], with_numpy[0])
        assert with_c[1] == with_numpy[1] and with_c[2] == with_numpy[2] and with_c[3] == with_numpy[3]


def test_some_rings_really_find_a_burst(monkeypatch):
    """The comparison above must not be two Nones."""
    _native()
    found = sum(sync_lookback.find_sync_burst(*_ring(100 + seed)[:1], SPS, _ring(100 + seed)[1]) is not None
                for seed in range(8))
    assert found >= 3, found


def test_more_candidates_than_the_first_buffer_are_all_returned(monkeypatch):
    """Pure repetition of the sync word makes thousands of candidates: the call repeats with room."""
    _native()
    symbols = np.tile(np.concatenate((SYNC_WORD, np.zeros(FRAME - len(SYNC_WORD)))), 28)
    ring = _pulse_train(symbols, 40 * SPS, int(RING_SYMBOLS * SPS))
    x = ring.astype(np.float64)
    span = len(x) - 1 - 8
    expected = sync_lookback._numpy_candidates(x, span, SPS)
    got = sync_lookback._native_candidates(x, span, SPS)
    assert len(got) == len(expected) > 0
    assert [(c[1], c[2]) for c in got] == [(c[1], c[2]) for c in expected]


def test_too_short_a_ring_and_silence_give_nothing():
    _native()
    assert sync_lookback.find_sync_burst(np.zeros(int(100 * SPS), np.float32), SPS) is None
    ring = np.zeros(int(RING_SYMBOLS * SPS), np.float32)
    assert sync_lookback.find_sync_burst(ring, SPS) is None
    assert sync_lookback._native_candidates(ring.astype(np.float64), len(ring) - 9, SPS) == []


def test_without_the_library_the_numpy_search_runs(monkeypatch):
    ring, gain = _ring(3)
    monkeypatch.setattr(sync_lookback, "_native_library", lambda: None)
    assert sync_lookback._native_candidates(np.asarray(ring, np.float64), len(ring) - 9, SPS) is None
    sync_lookback.find_sync_burst(ring, SPS, gain, {"verbose": False})     # does not raise
