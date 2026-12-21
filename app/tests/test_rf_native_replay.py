# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Production IQ replay: native planning, post-resampler input, pacing and tail handling."""
import json
import os
from pathlib import Path
import re
import subprocess
import time

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
PLANNER = ROOT / "native_ui/bin/pending/rfplan_plan.exe"
BACKEND = Path(os.environ.get("STD_T98_RF_BACKEND_TEST_EXE") or ROOT / "app/core/rf/chanbank/rf_backend.exe")
pytestmark = pytest.mark.skipif(not PLANNER.is_file() or not BACKEND.is_file(), reason="native replay candidates not built")
BASE = ["--config", str(ROOT / "config/profiles/rtl-sdr.toml"), "--band", "351", "--c-frontend", "--c-chanbank"]


def plan(args):
    request = dict(args=args, distribution_root=str(ROOT), custom_bands="", program_exists=True)
    result = subprocess.run([str(PLANNER)], input=json.dumps(request).encode(), capture_output=True, timeout=30)
    return json.loads(result.stdout)


def execute(tmp_path, content, extra=()):
    capture = tmp_path / "capture with spaces.cf32"
    capture.write_bytes(content)
    reply = plan([*BASE, "--replay", str(capture)])
    assert reply["kind"] == "plan", reply
    path = tmp_path / "plan.json"; path.write_text(json.dumps(reply["plan"]))
    command = [str(BACKEND), "--app-root", str(ROOT / "app"), "--plan", str(path), "--replay", str(capture),
               "--realtime-replay", "--frames-out", str(tmp_path / "frames.bin"), "--status-out", str(tmp_path / "status.txt"), *extra]
    env = dict(os.environ, PATH=str(ROOT / "python/Library/bin") + os.pathsep + os.environ.get("PATH", ""))
    started = time.monotonic()
    result = subprocess.run(command, capture_output=True, env=env, timeout=30)
    return result, time.monotonic() - started, reply["plan"]


def test_replay_joins_after_the_first_resampler():
    local = plan(BASE)["plan"]
    replay = plan([*BASE, "--replay", "capture.cf32", "--auto-gain"])["plan"]
    assert replay["frontend"]["interp"] == replay["frontend"]["decim"] == 1
    assert replay["frontend"]["phase_inc"] is None
    assert replay["frontend"]["resampler_taps"] == [0]
    assert replay["frontend"]["input_rate"] == local["monitors"]["rate"]
    assert replay["bank"] == local["bank"] and replay["correlator"] == local["correlator"]
    assert not replay["gain"]["auto"] and not replay["monitors"]["freq_auto"]
    assert replay["replay"]["realtime"]


def test_network_input_and_replay_are_mutually_exclusive():
    result = plan([*BASE, "--replay", "capture.cf32", "--rf-remote", "127.0.0.1"])
    assert result["kind"] == "error" and "mutually exclusive" in result["message"]


def test_replay_is_paced_and_consumes_the_last_partial_batch(tmp_path):
    configuration = plan([*BASE, "--replay", "capture.cf32"])["plan"]
    rate = configuration["frontend"]["input_rate"]
    count = int(rate * .2) + 123
    result, elapsed, _ = execute(tmp_path, np.zeros(count, dtype=np.complex64).tobytes())
    assert result.returncode == 0, result.stderr
    duration = float(re.search(rb"([0-9.]+) s: [0-9]+ frames", result.stdout)[1])
    assert duration == pytest.approx(count / rate, abs=.00051)
    assert elapsed >= .19


def test_replay_rejects_incomplete_complex_samples(tmp_path):
    result, _, _ = execute(tmp_path, b"invalid")
    assert result.returncode and b"complete complex" in result.stderr


def test_replay_rejects_nonfinite_iq(tmp_path):
    data = np.zeros(1000, np.complex64); data[100] = complex(float("nan"), 0)
    result, _, _ = execute(tmp_path, data.tobytes())
    assert result.returncode and b"non-finite" in result.stderr


def test_replay_obeys_an_existing_stop_file(tmp_path):
    stop = tmp_path / "stop"; stop.touch()
    result, elapsed, _ = execute(tmp_path, np.zeros(100000, np.complex64).tobytes(), ["--stop-file", str(stop)])
    assert result.returncode == 0, result.stderr
    assert b"0.000 s:" in result.stdout and elapsed < 3


def test_sample_clock_is_not_combined_with_realtime_replay(tmp_path):
    result, _, _ = execute(tmp_path, b"", ["--sample-clock"])
    assert result.returncode and b"wall clock" in result.stderr
