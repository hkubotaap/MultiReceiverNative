# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_health.exe (native_ui/audio/health_log.cpp) against core.audio.health_log.AudioHealthLog: the same events give the same log lines."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_health.exe", NATIVE / "build" / "audio_health.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_health.exe is not built")
sys.path.insert(0, str(APP))

from core.audio.health_log import AudioHealthLog, format_cpu  # noqa: E402

CPU = {"total": 21.4, "backend": 140.5, "audio": 2.49, "protocol": 4.0, "secret": 0.0, "gui": 25.5, "extra": 3.2}


class FakeSampler:
    def __init__(self):
        self.calls = 0

    def sample(self):
        self.calls += 1
        return dict(CPU) if self.calls > 1 else {}


def scenario(seed):
    rng = random.Random(seed)
    now, under, trim, steps = 0.0, 0, 0, []
    steps.append({"op": "collect", "now": now, "underflows": 0, "trims": 0})
    for _ in range(rng.randint(40, 160)):
        now += rng.choice([0.01, 0.08, 0.08, 0.2, 0.5, 1.5, 3.0, 9.0, 40.0])
        kind = rng.random()
        channel = rng.randint(1, 4)
        if kind < .45:
            rf = rng.choice([None, None, 0.08, 0.5, 2.0, 0.0])
            steps.append({"op": "arrival", "channel": channel, "missed": rng.choice([0, 0, 0, 1, 3]), "in_buffer": rng.random() < .6, "now": now, "rf_gap": rf})
        elif kind < .65:
            steps.append({"op": "ran_dry", "channel": channel, "now": now})
        elif kind < .75:
            steps.append({"op": "delivery", "seconds": rng.choice([0.01, 0.1, 0.25, 0.9])})
        else:
            under += rng.choice([0, 0, 0, 1, 4])
            trim += rng.choice([0, 0, 0, 2])
            steps.append({"op": "collect", "now": now, "underflows": under, "trims": trim})
    steps.append({"op": "collect", "now": now + 11, "underflows": under, "trims": trim})
    return steps


def python_lines(steps, tmp):
    log = AudioHealthLog(path=tmp / "py.log", interval=10, heartbeat=60, sampler=FakeSampler())
    lines = []
    for step in steps:
        op = step["op"]
        if op == "arrival":
            log.arrival(step["channel"], step["missed"], step["in_buffer"], step["now"], step["rf_gap"])
        elif op == "ran_dry":
            log.ran_dry(step["channel"], step["now"])
        elif op == "delivery":
            log.delivery(step["seconds"])
        else:
            lines.append(log.collect(step["now"], step["underflows"], step["trims"]))
    return lines


def native_lines(steps, tmp):
    request = {"path": str(tmp / "cpp.log"), "interval": 10, "heartbeat": 60, "cpu": CPU, "steps": steps}
    done = subprocess.run([str(EXE)], input=json.dumps(request), capture_output=True, text=True, check=True)
    reply = json.loads(done.stdout)
    assert reply["ok"], reply
    return reply["lines"]


def body(line):
    return None if line is None else line.split(" ", 2)[2]   # the time stamp is the wall clock


@pytest.mark.parametrize("seed", range(40))
def test_health_log_lines_match(seed, tmp_path):
    steps = scenario(seed)
    expected = python_lines(steps, tmp_path)
    actual = native_lines(steps, tmp_path)
    assert [body(line) for line in actual] == [body(line) for line in expected]


def test_scenarios_reach_every_counter(tmp_path):
    text = "\n".join(body(line) or "" for seed in range(40) for line in python_lines(scenario(seed), tmp_path))
    for field in ("dry_late=1", "dry_rf=1", "late_gaps=1", "deliver_late=1", "under=4", "trim=2"):
        assert field in text, field


def test_append_writes_crlf_lines(tmp_path):
    path = tmp_path / "cpp.log"
    request = {"path": str(path), "interval": 10, "heartbeat": 60, "cpu": {}, "steps": [{"op": "append", "line": "one"}, {"op": "append", "line": "日本語"}]}
    subprocess.run([str(EXE)], input=json.dumps(request), capture_output=True, text=True, check=True)
    python = AudioHealthLog(path=tmp_path / "py.log", sampler=FakeSampler())
    python.append("one")
    python.append("日本語")
    assert path.read_bytes() == (tmp_path / "py.log").read_bytes()


def test_cpu_format_is_the_python_one():
    assert format_cpu(CPU).startswith(" | cpu total=21%")
