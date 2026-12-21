# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
import os
import sys

import pytest

from core.audio.health_log import AudioHealthLog, CpuSampler, format_cpu


class FakeSampler:
    def __init__(self):
        self.calls = 0

    def sample(self):
        self.calls += 1
        return {"total": 20.0, "backend": 140.0, "audio": 2.0} if self.calls > 1 else {}


def make_log(tmp_path):
    return AudioHealthLog(path=tmp_path / "health.log", interval=10, heartbeat=60, sampler=FakeSampler())


def test_late_empty_buffer_counts_as_dry_late(tmp_path):
    log = make_log(tmp_path)
    assert log.collect(0.0, 0, 0) is None            # baseline
    log.arrival(1, 0, False, 1.00)                     # call starts (no previous burst)
    log.arrival(1, 0, True, 1.08)
    log.ran_dry(1, 1.30)
    log.arrival(1, 0, False, 1.60)                     # no loss, 0.52 s after the previous burst
    line = log.collect(10.0, 0, 0)
    assert "dry_late=1(0.52s)" in line and "dry_rf=0" in line
    assert "late_gaps=1" in line and "max_late=0.52s" in line
    assert "cpu total=20% backend=140% audio=2%" in line


def test_lost_bursts_count_as_dry_rf_not_late(tmp_path):
    log = make_log(tmp_path)
    log.collect(0.0, 0, 0)
    log.arrival(1, 0, True, 1.00)
    log.ran_dry(1, 1.30)
    log.arrival(1, 8, False, 1.70)                     # 8 bursts lost on air
    line = log.collect(10.0, 0, 0)
    assert "dry_late=0" in line and "dry_rf=1" in line and "late_gaps=0" in line


def test_new_transmission_and_call_end_are_not_gaps(tmp_path):
    log = make_log(tmp_path)
    log.collect(0.0, 0, 0)
    log.collect(10.0, 0, 0)                            # heartbeat line, starts the 60 s quiet period
    log.arrival(1, 0, True, 11.0)
    log.ran_dry(1, 11.3)                               # call ended, buffer drained
    log.arrival(1, 0, False, 15.0)                     # next call 4 s later
    assert log.collect(20.0, 0, 0) is None             # nothing eventful, heartbeat not yet due


def test_underflow_and_trim_are_deltas_and_quiet_intervals_are_skipped(tmp_path):
    log = make_log(tmp_path)
    log.collect(0.0, 5, 7)
    assert "under=0 trim=0" in log.collect(10.0, 5, 7)   # first line = heartbeat
    assert log.collect(20.0, 5, 7) is None
    assert "under=2 trim=1" in log.collect(30.0, 7, 8)
    assert log.collect(80.0, 7, 8) is None
    assert log.collect(90.0, 7, 8) is not None           # heartbeat 60 s after the last line


def test_append_writes_and_rotates(tmp_path, monkeypatch):
    import core.audio.health_log as module
    monkeypatch.setattr(module, "LOG_MAX_BYTES", 10)
    log = make_log(tmp_path)
    log.append("first line")
    log.append("second line")
    assert (tmp_path / "health.log").read_text(encoding="utf-8") == "second line\n"
    assert (tmp_path / "health.log.1").read_text(encoding="utf-8") == "first line\n"


def test_format_cpu_orders_roles():
    assert format_cpu({}) == ""
    assert format_cpu({"gui": 5, "total": 10, "backend": 100}) == " | cpu total=10% backend=100% gui=5%"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows CPU counters")
def test_cpu_sampler_reads_own_process(tmp_path):
    pid_file = tmp_path / "pids.json"
    pid_file.write_text(json.dumps({"backend": os.getpid()}), encoding="utf-8")
    sampler = CpuSampler(pid_file)
    assert sampler.sample() == {}
    sum(i * i for i in range(300_000))                  # burn a little CPU
    cpu = sampler.sample()
    assert cpu["backend"] > 0 and 0 <= cpu["total"] <= 100


def test_a_gap_already_there_at_the_rf_backend_is_a_loss_on_air_not_a_late_delivery(tmp_path):
    # A 1.5 s sync loss arrives with missed=0 (the correlator tracks ~1 s), which used
    # to be counted as late; the backend's own frame times show the gap was on air.
    log = make_log(tmp_path)
    log.collect(0.0, 0, 0)
    log.arrival(1, 0, True, 1.00, rf_gap=0.08)
    log.ran_dry(1, 1.30)
    log.arrival(1, 0, False, 2.50, rf_gap=1.50)
    line = log.collect(10.0, 0, 0)
    assert "dry_late=0" in line and "dry_rf=1" in line and "late_gaps=0" in line


def test_a_burst_made_on_time_but_delivered_late_is_still_late(tmp_path):
    log = make_log(tmp_path)
    log.collect(0.0, 0, 0)
    log.arrival(1, 0, True, 1.00, rf_gap=0.08)
    log.ran_dry(1, 1.30)
    log.arrival(1, 0, False, 2.20, rf_gap=0.08)
    line = log.collect(10.0, 0, 0)
    assert "dry_late=1(1.20s)" in line and "dry_rf=0" in line
