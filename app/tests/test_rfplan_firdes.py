# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's rfplan_firdes.exe (rfplan/rf_firdes.cpp) against core.rf.native_firdes and firdes.make_rx_taps."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "rfplan_firdes.exe", NATIVE / "build" / "rfplan_firdes.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="rfplan_firdes.exe is not built")
sys.path.insert(0, str(APP))

from core.rf import native_firdes as nf  # noqa: E402
import firdes  # noqa: E402


def native(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return np.array(reply["taps"], dtype=np.float64)


def same(got, want, rel=2e-6):
    want = np.asarray(want, dtype=np.float64)
    assert got.shape == want.shape, (got.shape, want.shape)
    scale = max(float(np.abs(want).max()), 1e-30)
    assert float(np.abs(got - want).max()) <= rel * scale, (float(np.abs(got - want).max()), scale)


@pytest.mark.parametrize("kind", [nf.WIN_HAMMING, nf.WIN_BLACKMAN, nf.WIN_KAISER])
def test_low_pass(kind):
    for fs, cutoff, trans in ((1.0, .21, .1), (62500.0, 2200.0, 600.0), (1200000.0, 100000.0, 30000.0)):
        want = nf.low_pass(10.0, fs, cutoff, trans, kind, 7.0)
        same(native(dict(op="low_pass", gain=10.0, fs=fs, cutoff=cutoff, trans=trans, window=kind, beta=7.0)), want)


def test_low_pass_2_for_the_channelizer():
    for rate, cutoff in ((800000.0, 3125.0), (1200000.0, 4687.5)):
        want = nf.low_pass_2(1.0, rate, cutoff, cutoff * 0.5, 80.0, nf.WIN_BLACKMAN_HARRIS)
        same(native(dict(op="low_pass_2", gain=1.0, fs=rate, cutoff=cutoff, trans=cutoff * .5, attenuation=80.0, window=nf.WIN_BLACKMAN_HARRIS)), want)


@pytest.mark.parametrize("ratio", [(2, 3), (1, 1), (3, 4), (320, 441), (160, 147), (10, 1), (5, 8)])
def test_resampler_default_taps(ratio):
    same(native(dict(op="resampler", interp=ratio[0], decim=ratio[1], fractional_bw=0)), nf.design_resampler_filter(ratio[0], ratio[1], 0))


def test_rx_taps():
    for fs, ntaps in ((62500.0, 520), (96000.0, 480), (62500.0, 257)):
        same(native(dict(op="rx", fs=fs, sym_rate=2400.0, alpha=0.2, ntaps=ntaps)), np.array(firdes.make_rx_taps(fs, 2400.0, 0.2, ntaps)), rel=1e-5)


def test_kaiser():
    for n, beta in ((10, 7.0), (101, 8.0), (520, 8.0), (2, 5.0)):
        same(native(dict(op="kaiser", n=n, beta=beta)), np.kaiser(n, beta), rel=1e-6)
