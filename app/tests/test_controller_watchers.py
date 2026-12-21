# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_watchers.exe against Controller._check_notifications and _check_health."""
import json
from pathlib import Path
import random
import subprocess
import sys
from types import SimpleNamespace

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_watchers.exe", NATIVE / "build" / "controller_watchers.exe",
                        NATIVE / "build" / "Release" / "controller_watchers.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_watchers.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

CSMS = ["A1", "B2", "日本局", "C3"]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def scenario(rng):
    slot_frequency = [(slot, 351293750 + 6250 * slot) for slot in range(1, rng.randint(4, 9))]
    values = {}
    if rng.random() < .8:
        values["notify_csms"] = rng.choice([["A1"], ["A1", "B2"], "日本局,C3", [], ["a1 ", "B2、C3"]])
    if rng.random() < .8:
        values["notify_user_codes"] = rng.choice([[1], [1, 2, "3"], "5 6", [], [101]])
    if rng.random() < .5:
        values["notify_cooldown_seconds"] = rng.choice([0, 5, 30, "x", True])
    if rng.random() < .5:
        values["health_stall"] = rng.choice([True, False])
    if rng.random() < .6:
        values["health_freq_hz"] = rng.choice([0, 100, 300, "x"])
    if rng.random() < .6:
        values["health_quiet_minutes"] = rng.choice([0, 1, 2])
    notify_frequencies = [f for _s, f in rng.sample(slot_frequency, rng.randint(0, 3))]
    steps, now = [], 1000.0
    for number in range(rng.randint(60, 140)):
        now += rng.choice([0.1, 0.4, 0.9, 1.5, 2.6, 30.0, 70.0])
        channels = {}
        for slot, _f in slot_frequency:
            if rng.random() < .15:   # a channel the raster does not have is fine too
                continue
            opened = rng.random() < .45
            channels[str(slot)] = dict(rx_status="OPEN" if opened else "CLOSE", audio_status=rng.choice(["Idle", "Playing", "Key required", "Replaying from start"]),
                                       csm=rng.choice([None, None, "", "A1", "B2", "日本局"]) if opened else None,
                                       sacch=rng.choice([None, {}, dict(UserCode=rng.choice([1, 2, 3, 5, 101, 9]), CallStat=rng.choice([0, 1, 2]))]) if opened else None)
        steps.append(dict(op="calls", now=now, channels=channels))
        if number % 3 == 0:
            steps.append(dict(op="health", now=now, stalled=rng.random() < .2, active=rng.random() < .5,
                              freq_error=rng.choice([None, dict(channels=3, estimate_hz=rng.choice([20.0, 150.0, -400.0, 900.0])),
                                                     dict(channels=1, estimate_hz=500.0), dict(estimate_hz=500.0)])))
        if rng.random() < .03:
            steps.append(dict(op="reset", now=now))
    return values, notify_frequencies, slot_frequency, steps


def python_side(values, notify_frequencies, slot_frequency, steps, monkeypatch):
    from core.pipeline.multi_stack_dashboard import ChannelView
    from test_controller_usage_status import make_controller
    c = make_controller([dict(channel_id=1, number=1, group="CH", frequency_hz=351293750.0)])
    c.audio = SimpleNamespace(values=values, memory=True, roles=lambda: {"notify": notify_frequencies}, reload=lambda: None)
    c.slot_frequency = dict(slot_frequency)
    captured = []
    c._notify = lambda title, body, slot=None, category="call", entries=(): captured.append(dict(title=title, body=body, slot=slot, category=category, entries=list(entries)))
    out = []
    for step in steps:
        captured.clear()
        if step["op"] == "calls":
            views = {int(cid): ChannelView(int(cid), **v) for cid, v in step["channels"].items()}
            c._check_notifications(views, step["now"])
        elif step["op"] == "health":
            c._check_health(step["now"], "STALLED" if step["stalled"] else "RUNNING", step["freq_error"], step["active"])
        elif step["op"] == "reset":
            c.health.reset(step["now"])
        out.append(dict(op=step["op"], notices=list(captured)))
    return out


@pytest.mark.parametrize("seed", range(12))
def test_the_watchers_match_the_python_controller(seed, monkeypatch):
    rng = random.Random(1300 + seed)
    values, notify_frequencies, slot_frequency, steps = scenario(rng)
    expected = python_side(values, notify_frequencies, slot_frequency, steps, monkeypatch)
    result = native(dict(values=values, notify_frequencies=notify_frequencies, slot_frequency=slot_frequency, steps=steps))
    assert result["ok"], result
    assert json.loads(json.dumps(result["steps"])) == json.loads(json.dumps(expected))
    assert any(step["notices"] for step in expected if step["op"] == "calls") or not (values.get("notify_csms") or values.get("notify_user_codes") or notify_frequencies)
