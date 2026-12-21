# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The RF program's monitors in C (core/rf/chanbank/rf_monitors.c) against the Python ones.

The spectrum (spectrum.measure, float16 encoding), the channel powers (channel_energy), the frequency error's
per-channel offsets (freq_error.channel_offsets) agree within float rounding (FFTW against NumPy's FFT); the
unknown-signal marks, fed the same spectra, publish the same texts."""
import ctypes
import json

import numpy as np
import pytest

from core.rf import native
from core.rf.channel_energy import channel_powers
from core.rf.freq_error import channel_offsets
from core.rf.spectrum import FFT_SIZE, measure
from core.rf.unknown_signals import PUBLISH_SECONDS, SYNC_RECENT_SEC, UnknownSignalTracker

RATE, SPACING, CHANNELS = 800000.0, 6250.0, 97


@pytest.fixture(scope="module")
def lib():
    try:
        library = native.load_library()
    except OSError:
        library = None
    if library is None or not hasattr(library, "mon_test_spectrum"):
        pytest.skip("chanbank.dll without rf_monitors.c")
    vp = ctypes.c_void_p
    library.mon_test_spectrum.argtypes = [vp, ctypes.c_int, vp]
    library.mon_test_channel_powers.argtypes = [vp, ctypes.c_double, ctypes.c_int, ctypes.c_double, vp]
    library.mon_test_offsets.argtypes = [vp, ctypes.c_double, ctypes.c_double, vp, ctypes.c_int, vp]
    library.mon_test_unknown.argtypes = [ctypes.c_int, vp, ctypes.c_double, ctypes.c_int, ctypes.c_double, vp,
                                         ctypes.c_double, ctypes.c_char_p, ctypes.c_int]
    library.mon_half.argtypes = [ctypes.c_float]
    library.mon_half.restype = ctypes.c_uint16
    return library


def band(rng, seconds, stations=6, noise=0.01):
    """The channelizer input: FM stations on raster channels in noise."""
    n = int(RATE * seconds)
    t = np.arange(n) / RATE
    iq = noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    for channel in rng.choice(CHANNELS, stations, replace=False):
        offset = (channel - CHANNELS // 2) * SPACING + rng.uniform(-300, 300)
        phase = 2 * np.pi * offset * t + np.cumsum(rng.choice([-945.0, -315.0, 315.0, 945.0], n // 333 + 1).repeat(333)[:n]) * 2 * np.pi / RATE
        iq += rng.uniform(0.01, 0.3) * np.exp(1j * phase)
    return iq.astype(np.complex64)


def test_float16(lib):
    rng = np.random.default_rng(0)
    values = np.concatenate((rng.uniform(-200, 10, 20000), [0.0, -0.0, 65504.0, 65520.0, 1e9, 6.1e-5, 5.9e-8, 2.9e-8,
                                                            -110.03125, -99.984375])).astype(np.float32)
    got = np.array([lib.mon_half(float(v)) for v in values], np.uint16)
    np.testing.assert_array_equal(got, values.astype("<f2").view(np.uint16))


@pytest.mark.parametrize("seed", range(4))
def test_spectrum(lib, seed):
    rng = np.random.default_rng(seed)
    iq = band(rng, 0.05, stations=int(rng.integers(0, 12)), noise=float(rng.choice([1e-4, 0.01, 0.2])))
    expected = measure(iq)
    db = np.zeros(FFT_SIZE, np.float32)
    assert lib.mon_test_spectrum(np.ascontiguousarray(iq).ctypes.data, len(iq), db.ctypes.data) == 1
    np.testing.assert_allclose(db, expected, atol=0.01)
    halves_c, halves_py = db.astype("<f2").astype(np.float32), expected.astype("<f2").astype(np.float32)
    assert np.mean(halves_c == halves_py) > 0.99      # the published bins (float16): rounding edges only


def test_channel_powers(lib):
    rng = np.random.default_rng(1)
    for _ in range(20):
        db = rng.uniform(-120, -20, FFT_SIZE).astype(np.float32)
        offsets = [(index - CHANNELS // 2) * SPACING for index in range(CHANNELS)]
        expected = channel_powers(db, RATE, offsets)
        out = np.zeros(CHANNELS)
        lib.mon_test_channel_powers(db.ctypes.data, RATE, CHANNELS, SPACING, out.ctypes.data)
        np.testing.assert_allclose(out, expected, rtol=0, atol=1e-9)


@pytest.mark.parametrize("seed", range(3))
def test_frequency_offsets(lib, seed):
    rng = np.random.default_rng(seed)
    block = band(rng, (1 << 18) / RATE + 1e-6, stations=8, noise=0.01)[:1 << 18]
    channels = sorted(rng.choice(CHANNELS, 4, replace=False).tolist())
    freqs = np.array([(channel - CHANNELS // 2) * SPACING for channel in channels], dtype=np.float64)
    expected = channel_offsets(block, RATE, freqs.tolist(), SPACING)
    out = np.zeros(len(freqs))
    assert lib.mon_test_offsets(np.ascontiguousarray(block).ctypes.data, RATE, SPACING, freqs.ctypes.data, len(freqs),
                                out.ctypes.data) == 0
    np.testing.assert_allclose(out, expected, atol=0.05)


def test_unknown_signal_texts(lib):
    """attach_unknown_signals' on_spectrum, frame by frame, with the same spectra and sync times."""
    rng = np.random.default_rng(2)
    tracker, state, texts_py, texts_c = UnknownSignalTracker(CHANNELS), {"sent": None, "sent_at": 0.0}, [], []
    last_detect = np.zeros(CHANNELS)
    out = ctypes.create_string_buffer(65536)
    loud = rng.choice(CHANNELS, 8, replace=False)
    now = 100.0
    for frame in range(400):
        now += 0.1
        db = rng.normal(-110, 2, FFT_SIZE).astype(np.float32)
        for channel in loud:
            if rng.random() < 0.7:
                centre = FFT_SIZE // 2 + int(round((channel - CHANNELS // 2) * SPACING / (RATE / FFT_SIZE)))
                db[centre - 12:centre + 13] += rng.uniform(5, 40)
        if rng.random() < 0.2:
            last_detect[rng.choice(loud)] = now - rng.uniform(0, 1.5)
        powers = channel_powers(db, RATE, [(i - CHANNELS // 2) * SPACING for i in range(CHANNELS)])
        excluded = {i for i in range(CHANNELS) if now - last_detect[i] <= SYNC_RECENT_SEC}
        marked = {str(i + 1): v for i, v in tracker.update(powers, excluded, now).items()}
        if marked != state["sent"] or now - state["sent_at"] >= PUBLISH_SECONDS:
            texts_py.append(json.dumps({"unknown_signals": marked}, separators=(",", ":"), ensure_ascii=True))
            state["sent"], state["sent_at"] = marked, now
        size = lib.mon_test_unknown(int(frame == 0), np.ascontiguousarray(db).ctypes.data, RATE, CHANNELS, SPACING,
                                    np.ascontiguousarray(last_detect).ctypes.data, now, out, len(out))
        if size > 0:
            texts_c.append(out.value.decode())
        assert texts_c == texts_py, frame
    assert len(texts_py) > 50 and any(len(json.loads(t)["unknown_signals"]) for t in texts_py)
