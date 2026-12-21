# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""SDR ring overflows are counted and shown next to the 取りこぼし, so lost samples can be told apart:
host side (the flowgraph read too late) vs. before the ring (USB / dongle)."""
from app.perf_monitor import RfRate
from core.rf import sdr_overflow, spectrum


def test_overflows_are_the_device_rings_count(monkeypatch):
    monkeypatch.setattr(sdr_overflow, "_counter", lambda: 5)
    assert sdr_overflow.overflow_count() == 5
    monkeypatch.setattr(sdr_overflow, "_counter", lambda: 1 / 0)
    assert sdr_overflow.overflow_count() is None            # a counter that fails is not a number


def test_not_counted_without_a_local_sdr(monkeypatch):
    monkeypatch.setattr(sdr_overflow, "_counter", None)
    assert sdr_overflow.overflow_count() is None
    sdr_overflow.use_counter(lambda: 3)
    try:
        assert sdr_overflow.overflow_count() == 3
    finally:
        sdr_overflow.use_counter(None)
    assert sdr_overflow.overflow_count() is None


def test_spectrum_status_carries_the_count_only_when_known():
    import numpy as np
    db = np.zeros(64, dtype=np.float32)
    assert spectrum.encode(db, 1, 351e6, 8e5, 100, 1.0, overflows=3)["ovf"] == 3
    assert "ovf" not in spectrum.encode(db, 1, 351e6, 8e5, 100, 1.0)


def state(count, at, ovf=None, rate=1000.0):
    value = {"count": count, "t": at, "rate": rate}
    if ovf is not None:
        value["ovf"] = ovf
    return value


def test_overflows_count_from_monitoring_start_and_across_backend_restarts():
    rf = RfRate()
    rf.feed(state(0, 0.0, ovf=5))          # 5 happened before the monitor looked
    rf.feed(state(1000, 1.0, ovf=7))
    assert rf.overflows == 2
    rf.feed(state(10, 2.0, ovf=0))         # backend restarted: its counter starts over
    rf.feed(state(1010, 3.0, ovf=1))
    assert rf.overflows == 3
    assert rf.overflow_text() == "・SDRあふれ 3回"


def test_lost_samples_without_overflows_point_at_usb_or_the_dongle():
    rf = RfRate()
    rf.feed(state(0, 0.0, ovf=0))
    rf.feed(state(9000, 10.0, ovf=0))      # 1 s of 10 never arrived, no overflow
    assert rf.lost_sec > 0.9
    assert "USB・ドングル側" in rf.overflow_text()


def test_backends_that_do_not_count_show_nothing():
    rf = RfRate()
    rf.feed(state(0, 0.0))
    rf.feed(state(1000, 1.0))
    assert rf.overflows is None and rf.overflow_text() == ""
