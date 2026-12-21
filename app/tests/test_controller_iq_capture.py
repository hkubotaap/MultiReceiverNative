# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's IqCapture (controller_iq_capture.exe) against a Python Controller: the capture status, the manual and conditional recording and their requests."""
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_iq_capture.exe", NATIVE / "build" / "controller_iq_capture.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_iq_capture.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

STAMP = re.compile(r"\d{8}_\d{6}")
FREQUENCIES = [(slot, 351293750 + 6250 * slot) for slot in range(1, 8)]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def random_request(rng):
    pool = [
        lambda: dict(action="iq_capture_seconds", value=rng.choice([10, 60, 600, 9, 601, True, "x", 30.5])),
        lambda: dict(action="iq_capture"),
        lambda: dict(action="iq_capture", slots=rng.choice([[1], [1, 2, 3], [1, 2, 3, 4, 5], [99], [], "x", None, [True]])),
        lambda: dict(action="iq_trigger", on=rng.choice([True, False, "x"])),
        lambda: dict(action="iq_trigger", user_codes=rng.choice(["1,2,3", "5 6、7", "", "x,9", 5])),
        lambda: dict(action="iq_trigger", frequencies=rng.choice(["CH3, ch 05", "351.2125", "351212500,CH2", "", "bad", "CH0"])),
        lambda: dict(action="iq_trigger", toggle_user_code=rng.choice([1, 5, 70000, -1, True, "x"])),
        lambda: dict(action="iq_trigger", add_user_codes=rng.choice(["8,9", "x", 4])),
        lambda: dict(action="iq_trigger", set_channels=rng.choice(["all", "none", "active", "bad", 3])),
        lambda: dict(action="iq_trigger", extra_frequencies=rng.choice(["351.3", "351300000, 351.4", "", 5])),
        lambda: dict(action="iq_trigger", clear_all=rng.choice([True, False, 1])),
        lambda: dict(action="iq_trigger", channels=rng.choice([[1, 2], [3], [99], [], "x"]), enabled=rng.choice([True, False, 1])),
        lambda: dict(action="iq_trigger", toggle_channel=rng.choice([1, 2, 3, 99, True, "x"])),
        lambda: dict(action="iq_trigger", keep=rng.choice([1, 20, 200, 0, 201, True, "x"])),
        lambda: dict(action="iq_trigger", on=True, keep=3, user_codes="1,2", toggle_channel=2),
        lambda: dict(action="iq_trigger", on=True, set_channels="all"),
    ]
    return rng.choice(pool)()


def script(rng):
    steps, now = [], 5000.0
    for number in range(rng.randint(80, 160)):
        roll = rng.random()
        if roll < .12:
            steps.append(dict(op="set", running=rng.random() < .85, session_ready=rng.random() < .85, iq_manual=rng.random() < .8, iq_trigger=rng.random() < .8,
                              accept=rng.random() < .85))
        elif roll < .42:
            steps.append(dict(op="request", request=random_request(rng)))
        elif roll < .55:
            steps.append(dict(op="status"))
        elif roll < .62:
            steps.append(dict(op="file", name=f"2026010{rng.randint(1, 9)}_0{rng.randint(1, 9)}0000_trig_uc{rng.randint(1, 9)}.cf32"))
        elif roll < .72:
            steps.append(dict(op="tick", state=rng.choice([None, {}, dict(state="recording", path="D:/x/iq_capture/a.cf32", seconds=rng.uniform(0, 60)),
                                                           dict(state="done", path="D:\\x\\iq_capture\\a.cf32", seconds=12.4, bytes=rng.choice([0, 6_400_000, 1234567890])),
                                                           dict(state="idle")])))
        else:
            now += rng.choice([0.3, 1.0, 2.0, 61.0])
            channels = {}
            for slot, _hz in FREQUENCIES:
                if rng.random() < .5:
                    channels[str(slot)] = dict(rx_status="OPEN", sacch=rng.choice([None, {}, dict(UserCode=rng.choice([1, 2, 3, 5, 9, 10]))]), csm=rng.choice([None, "A1"]))
            steps.append(dict(op="check", now=now, channels=channels))
        if rng.random() < .15:
            steps.append(dict(op="status"))
    steps.append(dict(op="status"))
    return steps


def python_side(steps, prefs, data_dir, accept_log):
    from app import iq_capture
    from core.pipeline.multi_stack_dashboard import ChannelView
    from core.rf.channel_plan import channel_labels
    from test_controller_usage_status import make_controller
    c = make_controller([dict(channel_id=1, number=1, group="CH", frequency_hz=351293750.0)])
    for key, value in prefs.items():
        c.preferences.set(key, value)
    c.slot_frequency = dict(FREQUENCIES)
    c._data_dir = lambda: str(data_dir)
    c.mock = False
    state = SimpleNamespace(accept=True, calls=[], aggregator=SimpleNamespace(iq_capture=None))
    state.capture_iq = lambda path, seconds: (state.calls.append(dict(path=str(path), seconds=seconds)), state.accept)[1]
    c.supervisor = state
    c.session_config, c.state = c.config, "running"
    flags = SimpleNamespace(iq_manual=True, iq_trigger=True)
    c._band_reception = lambda: flags
    changed = []
    c._publish_status = lambda: changed.append(True)
    labels = {str(k): v for k, v in channel_labels({str(k): v for k, v in FREQUENCIES}).items()}
    rate = iq_capture.capture_rate(c.config)
    out = []
    for step in steps:
        entry = dict(op=step["op"])
        changed.clear()
        if step["op"] == "set":
            c.state = "running" if step["running"] else "stopped"
            c.supervisor = state if step["session_ready"] else None
            c.session_config = c.config if step["session_ready"] else None
            flags.iq_manual, flags.iq_trigger = step["iq_manual"], step["iq_trigger"]
            state.accept = step["accept"]
        elif step["op"] == "request":
            before = c.message
            c.message = ""
            try:
                c._apply(dict(step["request"]))
                entry["error"] = None
            except ValueError as error:
                entry["error"] = str(error)
            entry["message"] = c.message if step["request"]["action"] == "iq_capture" else ""
            c.message = before
        elif step["op"] == "status":
            entry["status"] = c._capture_status()
        elif step["op"] == "check":
            views = {int(slot): ChannelView(int(slot), **v) for slot, v in step["channels"].items()}
            entry["started"] = c._check_iq_trigger(views, step["now"])
        elif step["op"] == "tick":
            if c.supervisor is not None:
                c.supervisor.aggregator.iq_capture = step["state"]
            before = c.message
            c.message = ""
            c._capture_tick()
            entry["changed"], entry["message"] = bool(changed), c.message
            c.message = before
        elif step["op"] == "file":
            path = Path(data_dir) / "iq_capture" / step["name"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        entry.update(active=c.capture["active"], text=c.capture["text"], last=c.iq_trigger_last, dirty=bool(c._trigger_dirty))
        out.append(entry)
    return out, state.calls, rate, labels


def normal(value, *dirs):
    text = json.dumps(value, ensure_ascii=False)
    for folder in dirs:
        text = text.replace(json.dumps(str(folder))[1:-1], "@")
    return json.loads(STAMP.sub("STAMP", text))


def run_case(steps, prefs, tmp_path):
    py_dir, cpp_dir = tmp_path / "py", tmp_path / "cpp"
    expected, py_calls, rate, labels = python_side(steps, prefs, py_dir, None)
    result = native(dict(data_dir=str(cpp_dir), rate=rate, slot_frequency=FREQUENCIES, labels=labels, preferences=prefs, steps=steps))
    assert result["ok"], result
    got = result["steps"]
    assert len(expected) == len(got)
    seen = {"started": 0}
    pairs = zip(expected, got)
    for number, (want, have) in enumerate(pairs):
        for key in ("active", "text", "last", "dirty"):
            assert normal(have[key], cpp_dir) == normal(want[key], py_dir), (number, steps[number], key)
        if want["op"] == "request":
            assert have["error"] == want["error"], (number, steps[number]["request"])
            assert normal(have["message"], cpp_dir) == normal(want["message"], py_dir), (number, steps[number]["request"])
        if want["op"] == "status":
            assert normal(have["status"], cpp_dir) == normal(want["status"], py_dir), number
        if want["op"] == "check":
            assert have["started"] == want["started"], number
            seen["started"] += want["started"]
        if want["op"] == "tick":
            assert (have["changed"], have["message"]) == (want["changed"], want["message"]), number
    assert normal(result["calls"], cpp_dir) == normal(py_calls, py_dir)
    assert normal(sorted(re.sub(r"\d{8}_\d{6}", "STAMP", f) for f in result["files"]), cpp_dir) == normal(sorted(re.sub(r"\d{8}_\d{6}", "STAMP", p.name) for p in (py_dir / "iq_capture").glob("*")) if (py_dir / "iq_capture").exists() else [], py_dir)
    return seen


@pytest.mark.parametrize("seed", range(10))
def test_matches_the_python_controller(seed, tmp_path):
    rng = random.Random(1900 + seed)
    prefs = {}
    if rng.random() < .6:
        prefs["capture_seconds"] = rng.choice([30, 60, "x", 5000])
    if rng.random() < .6:
        prefs.update(capture_trigger=rng.choice(["true", "false"]), capture_trigger_uc=rng.choice(["", "1,2", "9"]), capture_trigger_freq=rng.choice(["", "CH2, CH3", "351.2125"]),
                     capture_trigger_keep=rng.choice([2, 20, "x"]))
    run_case(script(rng), prefs, tmp_path)


def test_a_trigger_starts_captures_and_prunes_old_ones(tmp_path):
    steps = [dict(op="set", running=True, session_ready=True, iq_manual=True, iq_trigger=True, accept=True)]
    steps += [dict(op="file", name=f"2026010{n}_010000_trig_uc1.cf32") for n in range(1, 6)] + [dict(op="file", name="20260101_010000.cf32")]
    steps += [dict(op="request", request=dict(action="iq_trigger", on=True, user_codes="1,2", keep=3, toggle_channel=2))]
    now = 100.0
    for round_ in range(6):
        now += 70.0
        steps.append(dict(op="check", now=now, channels={"2": dict(rx_status="OPEN", sacch=dict(UserCode=1), csm="A1"), "3": dict(rx_status="OPEN", sacch=dict(UserCode=2))}))
        steps.append(dict(op="tick", state=dict(state="recording", path="x/a.cf32", seconds=3.0)))
        steps.append(dict(op="tick", state=dict(state="done", path="x/a.cf32", seconds=60.0, bytes=6400000)))
        steps.append(dict(op="status"))
    seen = run_case(steps, {}, tmp_path)
    assert seen["started"] >= 2
