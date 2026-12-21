# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""chanbank.dll's optimized paths keep the exact values of the original code.

The AVX2 angle (fast_atan2f eight at a time), the eight-input resampler and the DC blocker with its
state in locals are rearrangements of the same float operations: the symbols, the lookback ring and
the powers of a fixed input must stay bit for bit what the scalar code produced (the digest below
was taken with chanbank.dll before those changes, 87ec93f).

The digests are computed in a fresh interpreter: once GNU Radio has made FFT blocks in a process it
has loaded its FFTW wisdom, and FFTW may then plan the channel bank's and front end's FFTs another
way (other rounding) -- for the old code exactly as for the new, but not what the digests pin.
"""
import ctypes
import hashlib
import math
import os
import subprocess
import sys

import numpy as np
import pytest

from core.rf import channel_bank

pytestmark = pytest.mark.skipif(not channel_bank.available(), reason="chanbank library not built")

# sha256 of every call's symbols, lookback rings and powers (see _run) from the original scalar code
ORIGINAL_DIGEST = "e9dec2f61087d5b070dcec0e16a750933bf4d721c56f258388bd7cd758fd3125"


def _taps(count, cutoff, gain):
    """A Hamming-windowed sinc from Python floats only (the same on every NumPy and GNU Radio)."""
    middle = (count - 1) / 2
    taps = []
    for i in range(count):
        t = i - middle
        sinc = 2 * cutoff if t == 0 else math.sin(2 * math.pi * cutoff * t) / (math.pi * t)
        taps.append(gain * sinc * (0.54 - 0.46 * math.cos(2 * math.pi * i / (count - 1))))
    return np.asarray(taps, dtype=np.float32)


def _dsp(channels, squelch):
    interp, rate = 10, 62500.0
    sps = rate / 2400
    dsp = channel_bank.ChannelDsp(channels, interp, _taps(251, 2200.0 / rate, interp), squelch, 0.001,
                                  rate / (2 * math.pi * 315), 8192, _taps(520, 1300.0 / rate, 0.23), sps,
                                  0.06, 1.1, 0.1, 0.02, threads=2)
    dsp.set_lookback(6000)
    return dsp


# unit phasors for 64 phases, from Python's math (no NumPy transcendental in the input)
_PHASORS = np.asarray([complex(math.cos(2 * math.pi * i / 64), math.sin(2 * math.pi * i / 64)) for i in range(64)],
                      dtype=np.complex64)


def _inputs(call, channels, n):
    """Deterministic integer arithmetic: closed squelch, noise-like and FSK-like channels."""
    k = np.arange(n, dtype=np.int64) + call * 7919
    out = []
    for ch in range(channels):
        kind = (ch + call // 25) % 4
        if kind == 0:
            x = np.zeros(n, np.complex64)
        elif kind == 1:
            h = (k * 1103515245 + 12345 * (ch + 1)) % 2147483647
            re = ((h % 2001 - 1000) * 3).astype(np.float32) * np.float32(1e-6)
            im = (((h // 2001) % 2001 - 1000) * 3).astype(np.float32) * np.float32(1e-6)
            x = re + np.complex64(1j) * im
        else:
            symbols = ((k // 26 * 2654435761 + ch) % 4) * 2 - 3
            phase = np.cumsum(symbols * kind) % 64
            x = _PHASORS[phase] * np.complex64(0.05 if ch % 2 else 1e-3)
        out.append(np.ascontiguousarray(x, dtype=np.complex64))
    return out


def _run():
    digest = hashlib.sha256()
    dsp = _dsp(9, -40.0)
    sizes = [1, 3, 7, 8, 9, 15, 16, 17, 64, 300, 313, 1250, 2000]
    for call in range(120):
        n = sizes[call % len(sizes)]
        if call == 50:
            dsp.set_enabled(3, False)
        if call == 70:
            dsp.set_enabled(3, True)
        if call == 90:
            dsp.set_threshold(-100.0)
        for symbols in dsp.process(_inputs(call, 9, n)):
            digest.update(symbols.tobytes())
        for index in range(9):
            digest.update(dsp.lookback(index).tobytes())
        digest.update(dsp.powers().tobytes())
    dsp.close()
    return digest.hexdigest()


def _fresh(function):
    """``function``'s result from a new interpreter (no GNU Radio, no FFTW wisdom loaded)."""
    tests = os.path.dirname(os.path.abspath(__file__))
    code = "\n".join([
        "import os, sys",
        "if hasattr(os, 'add_dll_directory'):",
        "    for folder in sys.argv[3:]:",
        "        os.add_dll_directory(folder)",
        "sys.path[:0] = [sys.argv[1], os.path.dirname(sys.argv[1])]",
        "import test_chanbank_exact as t",
        "print(getattr(t, sys.argv[2])())",
    ])
    folders = list(_fresh.dll_folders)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(entry for entry in sys.path if entry))   # as this process
    out = subprocess.run([sys.executable, "-c", code, tests, function, *folders], capture_output=True, text=True,
                         timeout=300, cwd=os.path.dirname(tests), env=env)
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout.strip().splitlines()[-1]


# DLL folders added in this process (FFTW for chanbank.dll), handed to the fresh interpreter
_fresh.dll_folders = [folder for folder in [os.path.join(sys.prefix, "Library", "bin")]
                      + os.environ.get("STD_T98_TEST_DLL_DIRS", "").split(os.pathsep) if folder and os.path.isdir(folder)]


def test_channel_bank_output_is_bit_identical_to_the_original_code():
    assert _fresh("_run") == ORIGINAL_DIGEST


def test_avx2_angle_matches_the_scalar_fast_atan2f():
    lib = channel_bank.load_library()
    if not hasattr(lib, "cb_test_atan2"):
        pytest.skip("chanbank.dll without cb_test_atan2")
    vp = ctypes.c_void_p
    lib.cb_test_atan2.argtypes = [vp, vp, ctypes.c_int, ctypes.c_float, vp, vp]
    rng = np.random.default_rng(0)
    res = np.float32(0.003921569)
    specials = np.array([0, -0.0, np.nan, np.inf, -np.inf, 1, -1, 1e-38, 1e-45, 3e38, res, np.nextafter(res, 1),
                         np.nextafter(res, 0)], np.float32)
    for kind in range(5):
        n = 5003
        if kind == 0:
            x, y = rng.normal(0, 1, n), rng.normal(0, 1, n)
        elif kind == 1:
            x = rng.normal(0, 1, n)
            y = x * rng.choice([1, -1, 0.003921569, 1.0000001, 0.9999999], n)
        elif kind == 2:
            x, y = rng.choice(specials, n), rng.choice(specials, n)
        elif kind == 3:
            x = rng.normal(0, 1, n)
            y = x * rng.random(n) * 0.008
        else:
            x, y = rng.normal(0, 1e-30, n), rng.normal(0, 1e20, n)
        x, y = np.ascontiguousarray(x, np.float32), np.ascontiguousarray(y, np.float32)
        scalar, vector = np.empty(n, np.float32), np.empty(n, np.float32)
        lib.cb_test_atan2(y.ctypes.data, x.ctypes.data, n, 31.6, scalar.ctypes.data, vector.ctypes.data)
        assert scalar.tobytes() == vector.tobytes(), kind


# sha256 of the front end's outputs (see _run_front_end) from the original scalar code (87ec93f)
ORIGINAL_FRONT_END_DIGEST = "ea743ddc8a391b84f61e045a38800b776c72cb606ccecc240696248452713496"


def _run_front_end():
    """The live geometry: 2 MS/s in, x2/5, 166 resampler taps, 128-bin channelizer with 1861 taps,
    chunks of assorted sizes (the eight-lane and the one-by-one paths, chunk edges everywhere)."""
    from core.rf.frontend import FrontEnd
    resampler = _taps(166, 0.18 / 2, 2.0)
    pfb = _taps(1861, 3125.0 / 800000.0, 1.0)
    front = FrontEnd(128, pfb, 2, 5, resampler, None, list(range(97)), True)
    digest = hashlib.sha256()
    position = 0
    sizes = [1, 2, 3, 5, 7, 40, 41, 79, 80, 81, 333, 1000, 4096, 25000, 100000]
    for call in range(60):
        n = sizes[call % len(sizes)]
        k = np.arange(position, position + n, dtype=np.int64)
        position += n
        x = (_PHASORS[(k * 7) % 64] * np.complex64(0.3) + _PHASORS[(k * k + 3 * k) % 64] * np.complex64(0.01))
        x = np.ascontiguousarray(x, dtype=np.complex64)
        room = n * 2 // 5 + 8
        pre, cor = np.empty(room, np.complex64), np.empty(room, np.complex64)
        grid = np.empty((97, front.max_steps(room)), np.complex64)
        produced, steps = front.process(x, pre, cor, grid)
        digest.update(pre[:produced].tobytes())
        digest.update(cor[:produced].tobytes())
        digest.update(np.ascontiguousarray(grid[:, :steps]).tobytes())
    return digest.hexdigest()


def test_front_end_output_is_bit_identical_to_the_original_code():
    from core.rf import frontend
    if not frontend.available():
        pytest.skip("C front end not built")
    assert _fresh("_run_front_end") == ORIGINAL_FRONT_END_DIGEST
