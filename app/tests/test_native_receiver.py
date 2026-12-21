# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The receiver on the native runtime (STD_T98_NO_GR=1): no GNU Radio is imported, and it still demodulates.

Each scenario runs tests/native_harness.py in a fresh process, because the choice between GNU Radio and the
native runtime is made when the modules are imported.
"""
import json
import os
import subprocess
import sys

import pytest

HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "native_harness.py")


def run(scenario):
    env = dict(os.environ, STD_T98_NO_GR="1")
    done = subprocess.run([sys.executable, "-B", HARNESS, scenario], capture_output=True, text=True, timeout=180,
                          env=env)
    lines = [line for line in done.stdout.splitlines() if line.startswith("REPORT ")]
    assert lines, done.stdout[-2000:] + done.stderr[-2000:]
    report = json.loads(lines[-1][len("REPORT "):])
    assert report["gnuradio_loaded"] is False
    return report


@pytest.fixture(scope="module")
def chanbank_has_frontend():
    from core.rf.native import load_library
    try:
        if not hasattr(load_library(), "sd_xl_create"):
            pytest.skip("chanbank.dll without the stream filters")
    except OSError:
        pytest.skip("no chanbank.dll")


def test_a_station_is_received(chanbank_has_frontend):
    report = run("frames")
    assert report["channels"] == [60] and report["frames"] >= 20
    assert report["failure"] is None and report["overflows"] == 0


def test_band_switch_moves_to_the_new_channel_plan(chanbank_has_frontend):
    report = run("switch")
    assert report["before"] == [60] and report["after"] == [20] and report["failure"] is None


def test_iq_capture_records_the_requested_seconds(chanbank_has_frontend):
    report = run("capture")
    assert 0.95 <= report["seconds_recorded"] <= 1.2
    assert report["states"][-1] == "done"


def test_radio_failure_ends_the_graph_with_the_reason(chanbank_has_frontend):
    report = run("fail")
    assert report["ended"] and report["reason"] == "test device failure"


def test_data_reception_runs_on_the_c_filters(chanbank_has_frontend):
    """The GUI's データ受信: a fixed frequency and the scan; an idle scan branch does no filtering."""
    report = run("dqpsk")
    assert report["failure"] is None and report["channels"] == [60]
    assert report["fixed_samples"] > 48_000 and report["scan_branches"] == 3
    assert report["scan_samples"] > 0 and report["idle_scan_samples"] == 0


def test_replay_of_a_recording(chanbank_has_frontend):
    report = run("replay")
    assert report["channels"] == [60] and report["failure"] is None
