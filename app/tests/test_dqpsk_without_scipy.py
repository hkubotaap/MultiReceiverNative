# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The DQPSK receiver without scipy (its import was ~0.8 s of every receiver start)
must decode exactly as the scipy version did."""
import subprocess
import sys

import numpy as np
import pytest

from core.analysis import dqpsk_rtcm as d
from core.rf import native

signal = pytest.importorskip("scipy.signal")


def test_importing_the_receiver_does_not_import_scipy():
    code = "import sys, core.analysis.dqpsk_rtcm, core.rf.dqpsk_receiver; print('scipy' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_burst_gate_sections_are_scipys_butterworth():
    np.testing.assert_array_equal(d.BURST_SOS, signal.butter(5, 1800, fs=d.FS, output="sos"))


@pytest.mark.skipif(not native.available(), reason="chanbank.dll not built")
def test_c_sosfilt_is_bit_identical_to_scipy_across_chunks():
    x = np.random.default_rng(1).standard_normal(768 * 40) * 3000
    zi_c = zi_s = np.zeros((3, 2))
    for i in range(0, len(x), 768):
        y_c, zi_c = d.sosfilt(d.BURST_SOS, x[i:i + 768], zi_c)
        y_s, zi_s = signal.sosfilt(d.BURST_SOS, x[i:i + 768], zi=zi_s)
        np.testing.assert_array_equal(y_c, y_s)
        np.testing.assert_array_equal(zi_c, zi_s)


@pytest.mark.parametrize("n", [5760, 4096, 30000])
def test_welch_and_same_convolution_match_scipy(n):
    rng = np.random.default_rng(n)
    z = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    f, p = d.welch_two_sided(z, d.FS, min(4096, n))
    f_s, p_s = signal.welch(z, fs=d.FS, nperseg=min(4096, n), return_onesided=False)
    np.testing.assert_array_equal(f, f_s)
    np.testing.assert_allclose(p, p_s, rtol=1e-9, atol=1e-12 * p_s.max())
    np.testing.assert_allclose(d.convolve_same(z, d.RRC), signal.fftconvolve(z, d.RRC, mode="same"),
                               rtol=1e-9, atol=1e-9)


def recorded_sessions(limit=2):
    """Real channel IQ saved by the DQPSK receiver (std98_data/dqpsk/*/channel.cf32).
    Synthetic bursts are not used: the receiver gate and the timing search react to
    the exact-zero padding a synthetic test needs, which real IQ never contains."""
    import glob
    import os
    from core.audio.data_paths import resolve_data_dir
    root = os.path.join(str(resolve_data_dir(None, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "dqpsk")
    files = [p for p in glob.glob(os.path.join(root, "*", "channel.cf32")) if 2e6 < os.path.getsize(p) < 8e6]
    return sorted(files)[-limit:]


def receive(iq):
    results = []
    receiver = d.BurstReceiver(results.append)
    for i in range(0, len(iq), 4096):
        receiver.feed(iq[i:i + 4096])
    receiver.close()
    return results


@pytest.mark.parametrize("path", recorded_sessions() or [pytest.param(None, marks=pytest.mark.skip("no recorded DQPSK IQ"))])
def test_recorded_bursts_decode_exactly_as_with_scipy(monkeypatch, path):
    iq = np.fromfile(path, dtype=np.complex64)
    new = receive(iq)
    monkeypatch.setattr(d, "sosfilt", lambda sos, x, zi: signal.sosfilt(sos, x, zi=zi))
    monkeypatch.setattr(d, "welch_two_sided",
                        lambda z, fs, n: signal.welch(z, fs=fs, nperseg=n, return_onesided=False))
    monkeypatch.setattr(d, "convolve_same", lambda x, taps: signal.fftconvolve(x, taps, mode="same"))
    old = receive(iq)
    assert len(new) == len(old) > 0
    for a, b in zip(new, old):
        assert a["sample_offset"] == b["sample_offset"]
        np.testing.assert_array_equal(a["bits"], b["bits"])
        assert len(a["packets"]) == len(b["packets"])
