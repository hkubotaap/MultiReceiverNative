# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""受信の異常通知: SDR停止・周波数ずれ・交信の途絶を、続いたときに1回だけ知らせる。"""
from app.health_watch import FREQ_HOLD_SEC, HealthSettings, HealthWatcher


def freq(estimate, channels=3):
    return {"estimate_hz": estimate, "applied_hz": 0.0, "suggested_hz": estimate, "spread_hz": 10.0,
            "channels": channels, "samples": 20}


def keys(alerts):
    return [alert.key for alert in alerts]


def test_stall_is_reported_once_and_its_recovery_too():
    watch, settings = HealthWatcher(), HealthSettings()
    assert watch.update(1, settings, backend_state="RUNNING") == []
    assert keys(watch.update(2, settings, backend_state="STALLED")) == ["stall"]
    assert watch.update(3, settings, backend_state="STALLED") == []
    assert keys(watch.update(4, settings, backend_state="RUNNING")) == ["stall_recovered"]
    assert watch.update(5, HealthSettings(stall=False), backend_state="STALLED") == []


def test_frequency_error_must_last_before_it_is_reported():
    watch, settings = HealthWatcher(), HealthSettings(freq_hz=1000)
    assert watch.update(0, settings, freq_error=freq(1500)) == []
    assert watch.update(FREQ_HOLD_SEC - 1, settings, freq_error=freq(-1500)) == []
    alert = watch.update(FREQ_HOLD_SEC, settings, freq_error=freq(-1500))
    assert keys(alert) == ["freq"] and "-1500 Hz" in alert[0].body
    assert watch.update(FREQ_HOLD_SEC + 10, settings, freq_error=freq(1500)) == []
    # Back under 70 % clears it; a later drift is reported again.
    watch.update(FREQ_HOLD_SEC + 20, settings, freq_error=freq(600))
    watch.update(1000, settings, freq_error=freq(1200))
    assert keys(watch.update(1000 + FREQ_HOLD_SEC, settings, freq_error=freq(1200))) == ["freq"]


def test_one_station_or_switched_off_never_reports_frequency():
    watch = HealthWatcher()
    for now in (0, 1000):
        assert watch.update(now, HealthSettings(), freq_error=freq(3000, channels=1)) == []
        assert watch.update(now, HealthSettings(freq_hz=0), freq_error=freq(3000)) == []


def test_quiet_bands_are_reported_after_the_set_minutes():
    watch, settings = HealthWatcher(), HealthSettings(quiet_minutes=10)
    watch.reset(0)
    assert watch.update(599, settings) == []
    assert keys(watch.update(600, settings)) == ["quiet"]
    assert watch.update(700, settings) == []
    watch.update(800, settings, active=True)
    assert watch.update(1399, settings) == [] and keys(watch.update(1400, settings)) == ["quiet"]
    assert HealthWatcher().update(10 ** 6, HealthSettings()) == []          # off by default
