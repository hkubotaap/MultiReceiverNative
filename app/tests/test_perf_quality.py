# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from types import SimpleNamespace

from app import perf_monitor as pm


class FixedSampler:
    def __init__(self, **values):
        self.values = values

    def sample(self, roles=None):
        return dict(self.values)


class NoAudio:
    """AudioHealthTail stand-in: a fixed late_gaps count in the last minute."""

    def __init__(self, late=0):
        self.late = late
        self.events = []

    def start(self):
        pass

    def poll(self, now):
        pass

    def totals(self, now, window=60.0):
        return {"late_gaps": self.late} if self.late else {}


def view(session, received, lost):
    return SimpleNamespace(reception_quality={"session": session, "received": received, "lost": lost})


def monitor(cpu_backend=40.0, late=0):
    return pm.PerfMonitor(1.0, sampler=FixedSampler(total=20.0, backend=cpu_backend), audio_tail=NoAudio(late))


def feed_calls(mon, seconds, lost_share, channels=3, start=100.0):
    """Feed one call per channel for `seconds` seconds: 12 bursts/s/channel, `lost_share` of them lost."""
    received = lost = 0
    snapshot = None
    for second in range(seconds + 1):
        received += round(12 * (1 - lost_share)) if second else 0
        lost += round(12 * lost_share) if second else 0
        views = {c: view(f"call{c}", received, lost) for c in range(channels)}
        snapshot = mon.update(start + second, running=True, roles={}, channels=views)
    return snapshot


def test_loss_counts_only_increments_and_new_calls():
    loss = pm.ReceptionLoss()
    loss.feed(0.0, {1: view("a", 500, 100)})          # a call already running when monitoring began: baseline
    assert loss.totals() == (0, 0)
    loss.feed(1.0, {1: view("a", 512, 103)})
    assert loss.totals() == (12, 3)
    loss.feed(2.0, {1: view("b", 12, 0)})            # next call on the channel: counted from its start
    assert loss.totals() == (24, 3)
    loss.feed(3.0, {1: view("b", 6, 0)})             # counters went backwards: ignored, not negative
    assert loss.totals() == (24, 3)
    loss.feed(2.0 + pm.QUALITY_WINDOW_SEC + 1, {})
    assert loss.totals() == (0, 0)                   # older than the window: forgotten


def test_quality_is_not_judged_without_enough_calls():
    snapshot = feed_calls(monitor(), 3, 0.0, channels=1)
    assert snapshot.quality.level == pm.NONE and snapshot.quality.value == "通話なし"


def test_good_reception_is_reported_good():
    snapshot = feed_calls(monitor(), 30, 0.05)
    assert snapshot.quality.level == pm.OK and snapshot.quality.word == "良好"
    assert snapshot.diagnosis == "問題の兆候は見つかりません。"
    assert snapshot.level == pm.OK


def test_bad_quality_with_idle_pc_points_to_the_radio_side():
    snapshot = feed_calls(monitor(cpu_backend=35.0), 30, 0.45)
    assert snapshot.quality.level == pm.BAD and snapshot.quality.word == "不良"
    assert snapshot.load.level == pm.OK
    assert "電波側" in snapshot.diagnosis and "兆候は見つかりません" in snapshot.diagnosis
    assert snapshot.level == pm.BAD          # a healthy-looking CPU no longer hides a bad result


def test_bad_quality_with_busy_backend_points_to_the_pc_side():
    snapshot = feed_calls(monitor(cpu_backend=82.0), 30, 0.45)
    assert snapshot.load.level == pm.WARN and "1コアの 82%" in snapshot.load.detail
    assert "PC 側の負荷の兆候" in snapshot.diagnosis and "RF受信部の余裕" in snapshot.diagnosis


def test_late_deliveries_count_even_when_cpu_is_low():
    snapshot = feed_calls(monitor(cpu_backend=40.0, late=40), 30, 0.05)
    assert snapshot.load.level == pm.BAD and "遅着が直近1分に 40 件" in snapshot.load.detail
    assert "PC の余裕が少なくなっています" in snapshot.diagnosis


def test_sdr_overflow_increase_is_flagged():
    mon = monitor()
    for second in range(5):
        mon.update(100.0 + second, spectrum={"count": second * 800000, "t": 100.0 + second, "rate": 800000.0, "ovf": second * 2},
                   running=True, roles={})
    assert mon.rf.recent_overflows() == 8
    snapshot = mon.update(105.0, running=True, roles={})
    assert snapshot.load.level == pm.WARN and "SDRのあふれ" in snapshot.load.detail


def test_quality_alert_fires_once_after_a_minute_and_again_on_recovery():
    mon = monitor()
    bad = feed_calls(mon, 30, 0.45)
    assert mon.quality_alert(1000.0, bad) is None
    assert mon.quality_alert(1000.0 + pm.QUALITY_BAD_HOLD_SEC - 1, bad) is None
    assert mon.quality_alert(1000.0 + pm.QUALITY_BAD_HOLD_SEC, bad) == "low"
    assert mon.quality_alert(1100.0, bad) is None
    good = pm.Snapshot(bad.rf, bad.audio, bad.cpu, bad.gui, quality=pm.Item(pm.OK, "欠落 5%"))
    assert mon.quality_alert(1200.0, good) == "recovered"
    assert mon.quality_alert(1201.0, good) is None


def test_stopped_receiver_reports_nothing():
    snapshot = monitor().update(1.0, running=False, roles={})
    assert snapshot.quality.level == pm.NONE and snapshot.load.level == pm.NONE and snapshot.diagnosis == ""
