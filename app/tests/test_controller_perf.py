# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_perf.exe against app/perf_monitor.PerfMonitor: the same measurements in, the same snapshots, alerts, breakdown and logs out."""
import json
from pathlib import Path
import random
import re
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_perf.exe", NATIVE / "build" / "controller_perf.exe",
                        NATIVE / "build" / "Release" / "controller_perf.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_perf.exe is not built")
sys.path.insert(0, str(APP))

STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", re.M)


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def report(rng, process):
    blocks = {}
    for name in rng.sample(["sync_correlator", "spectrum", "freq_error", "level_meter", "protocol_loop", "audio_loop", "rf.demod", "rf.sync"], rng.randint(0, 5)):
        blocks[name] = dict(calls=rng.randint(1, 500), busy_ms=rng.uniform(0, 900), max_ms=rng.choice([1.0, 20.0, 150.0, 350.0, 800.0]))
        if name == "spectrum":
            blocks[name]["gap_ms"] = rng.choice([0, 40.0, 600.0, 1500.0])
    extra = {}
    if rng.random() < .5:
        extra["frame_delay_ms"] = rng.choice([0, 50.0, 700.0])
    if process == "backend" and rng.random() < .5:
        extra.update(sdr_ring_ms=rng.uniform(0, 300), sdr_overflows=rng.randint(0, 9))
    data = dict(lag_ms=rng.choice([0, 20.0, 310.0, 900.0]), gc_ms=rng.choice([0, 10.0, 500.0]), blocks=blocks)
    if extra:
        data["extra"] = extra
    return data


def scenario(rng):
    steps, now, count, tstamp, rate = [], 100.0, 0, 100.0, 1_000_000.0
    sessions = {c: [f"s{c}-0", 0, 0] for c in range(1, 6)}
    received = {}
    cpu_names = ["backend", "audio", "gui", "controller"]
    for number in range(rng.randint(80, 160)):
        dt = rng.choice([0.5, 1.0, 1.0, 2.0, 3.0, 11.0])
        now += dt
        if rng.random() < .03:
            steps.append(dict(op="reset"))
        if rng.random() < .25:
            steps.append(dict(op="append", text="".join(
                rng.choice(["audio dry_late=%d late_gaps=%d under=%d trim=%d\n", "  x dry_rf=%d late_gaps=%d under=%d trim=%d\r\n", "noise only\n"]).replace("%d", "%d") % tuple(
                    rng.randint(0, 6) for _ in range(4)) if False else rng.choice(
                    ["dry_late=%d late_gaps=%d under=%d trim=%d dry_rf=%d\n" % tuple(rng.randint(0, 6) for _ in range(5)), "just text\n", "  dry_rf=3 under=1  \n"])
                for _ in range(rng.randint(1, 3)))))
        tstamp += dt
        if rng.random() < .04:
            count, rate = 0, rng.choice([1_000_000.0, 2_000_000.0])   # a restart or a new rate
        count += int(dt * rate * rng.choice([1.0, 1.0, 0.99, 0.9, 0.5]))
        spectrum = rng.choice([None, {}, dict(count=count, t=tstamp, rate=rate, ovf=number // 7 if rng.random() < .7 else None), dict(count="x")])
        if spectrum and spectrum.get("ovf") is None:
            spectrum.pop("ovf", None)
        timing = []
        for process in rng.sample(["backend", "protocol", "audio", "secret"], rng.randint(0, 4)):
            if rng.random() < .6:
                received[process] = received.get(process, 0) + 1
            timing.append([process, received.setdefault(process, 1), report(rng, process)])
        channels = {}
        for channel, state in sessions.items():
            if rng.random() < .4:
                if rng.random() < .15:
                    state[0] = f"s{channel}-{number}"
                    state[1] = state[2] = 0
                state[1] += rng.randint(0, 30)
                state[2] += rng.randint(0, 12)
                if rng.random() < .05:
                    state[1] = max(0, state[1] - 40)
                channels[str(channel)] = dict(session=state[0], received=state[1], lost=state[2])
        cpu = []
        if rng.random() > .1:
            for name in rng.sample(cpu_names, rng.randint(0, 4)):
                cpu.append([name, rng.choice([5.0, 40.0, 72.0, 95.5, 120.0])])
            cpu.append(["total", rng.choice([10.0, 50.0, 88.0, 97.0])]) if rng.random() < .9 else None
        steps.append(dict(op="update", now=now, spectrum=spectrum, running=rng.random() > .05, timing=timing, channels=channels, cpu=cpu))
    return steps


def python_side(steps, audio_log, stall_log):
    from app import perf_monitor as pm

    class Sampler:
        plan = []

        def sample(self, roles=None):
            return dict((name, value) for name, value in self.plan)

    sampler = Sampler()
    monitor = pm.PerfMonitor(0.1, sampler=sampler, audio_tail=pm.AudioHealthTail(audio_log))
    monitor.breakdown.log_path = stall_log
    out = []
    item = lambda i: None if i is None else dict(level=i.level, value=i.value, detail=i.detail, word=i.word)
    for step in steps:
        entry = dict(op=step["op"])
        if step["op"] == "update":
            sampler.plan = [c for c in step["cpu"] if c]
            channels = {int(cid): type("V", (), dict(reception_quality=snap))() for cid, snap in step["channels"].items()}
            timing = {process: (received, rep) for process, received, rep in step["timing"]}
            snapshot = monitor.update(step["now"], step["spectrum"], step["running"], None, timing, channels)
            entry["snapshot"] = dict(rf=item(snapshot.rf), audio=item(snapshot.audio), cpu=item(snapshot.cpu), gui=item(snapshot.gui), quality=item(snapshot.quality),
                                     load=item(snapshot.load), rf_ratio=snapshot.rf_ratio, cpu_total=snapshot.cpu_total,
                                     cpu_roles=[[k, v] for k, v in snapshot.cpu_roles.items()], diagnosis=snapshot.diagnosis, level=snapshot.level,
                                     cause=list(monitor.cause(snapshot)))
            entry["alert"] = monitor.alert(step["now"], snapshot) or ""
            entry["quality_alert"] = monitor.quality_alert(step["now"], snapshot) or ""
        elif step["op"] == "append":
            with audio_log.open("ab") as handle:
                handle.write(step["text"].encode("utf-8"))
        elif step["op"] == "reset":
            monitor.reset()
        out.append(entry)
    rows = [[label, lag, gc, None if slowest is None else list(slowest), extra] for label, lag, gc, slowest, extra in monitor.breakdown.rows()]
    return out, dict(history=[[at, rf, cpu, backend] for at, rf, cpu, backend in monitor.history], rows=rows,
                     events=[text for _at, text in monitor.breakdown.events], audio=[[at, line] for at, _c, line in monitor.audio.events],
                     audio_received=monitor.audio.received, stall_received=monitor.breakdown.received)


@pytest.mark.parametrize("seed", range(10))
def test_matches_the_python_monitor(seed, tmp_path):
    rng = random.Random(1500 + seed)
    steps = scenario(rng)
    py_audio, py_stall = tmp_path / "py_audio.log", tmp_path / "py_stall.log"
    cpp_audio, cpp_stall = tmp_path / "cpp_audio.log", tmp_path / "cpp_stall.log"
    for path in (py_audio, cpp_audio):
        path.write_text("old dry_late=9\n", encoding="utf-8")
    expected_steps, expected = python_side(steps, py_audio, py_stall)
    result = native(dict(tick=0.1, audio_log=str(cpp_audio), stall_log=str(cpp_stall), steps=[s for s in steps]))
    assert result["ok"], result
    assert json.loads(json.dumps(result["steps"])) == json.loads(json.dumps(expected_steps))
    for key, value in expected.items():
        mapped = "audio_events" if key == "audio" else key
        assert json.loads(json.dumps(result[mapped])) == json.loads(json.dumps(value)), key
    py_text = STAMP.sub("", py_stall.read_text(encoding="utf-8")) if py_stall.exists() else ""
    cpp_text = STAMP.sub("", cpp_stall.read_text(encoding="utf-8")) if cpp_stall.exists() else ""
    assert cpp_text == py_text


STATUS_EXE = next((p for p in (NATIVE / "bin" / "controller_perf_status.exe", NATIVE / "build" / "controller_perf_status.exe") if p.is_file()), None)


def status_native(request):
    result = subprocess.run([str(STATUS_EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def status_script(rng):
    steps = []
    for step in scenario(rng):
        if step["op"] == "update":
            if rng.random() < .1:
                steps.append(dict(op="request", request=rng.choice([dict(action="perf", enabled=True), dict(action="perf", notify=False), dict(action="perf", notify=True),
                                                                    dict(action="perf", enabled=False), dict(action="perf", enabled="x"), dict(action="perf")])))
            if rng.random() < .05:
                steps.append(dict(op="running", value=rng.random() < .7))
            steps.append(dict(step, op="tick"))
            steps.append(dict(op="status", now=step["now"]))
        else:
            steps.append(step)
    steps.insert(0, dict(op="request", request=dict(action="perf", enabled=True)))
    return steps


@pytest.mark.skipif(STATUS_EXE is None, reason="controller_perf_status.exe is not built")
@pytest.mark.parametrize("seed", range(8))
def test_the_perf_status_and_requests_match_the_python_controller(seed, tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from app import perf_monitor as pm
    from test_controller_usage_status import make_controller
    rng = random.Random(1700 + seed)
    steps = status_script(rng)
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    py_audio, py_stall = tmp_path / "py_audio.log", tmp_path / "py_stall.log"
    cpp_audio, cpp_stall = tmp_path / "cpp_audio.log", tmp_path / "cpp_stall.log"
    for path in (py_audio, cpp_audio):
        path.write_text("old dry_late=9\n", encoding="utf-8")

    class Sampler:
        plan = []

        def sample(self, roles=None):
            return dict((name, value) for name, value in self.plan)

    sampler = Sampler()
    c = make_controller([dict(channel_id=1, number=1, group="CH", frequency_hz=351293750.0)])
    c.perf = pm.PerfMonitor(1.0, sampler=sampler, audio_tail=pm.AudioHealthTail(py_audio))
    c.perf.breakdown.log_path = py_stall
    c.state, c.window_pid, c.supervisor = "running", 0, SimpleNamespace(process_pids={})
    notices, expected = [], []
    c._notify = lambda title, body, slot=None, category="call", entries=(): notices.append(dict(title=title, body=body, category=category))
    c._publish_status = lambda: None
    clean = lambda status: json.loads(json.dumps({k: ([[row[1]] for row in v] if k == "stalls" else v) for k, v in status.items()}))
    for step in steps:
        entry = dict(op=step["op"])
        if step["op"] == "tick":
            clock[0] = step["now"]
            sampler.plan = [c_ for c_ in step["cpu"] if c_]
            notices.clear()
            channels = {int(cid): type("V", (), dict(reception_quality=snap))() for cid, snap in step["channels"].items()}
            timing = {process: (received, rep) for process, received, rep in step["timing"]}
            before = c._perf_at
            c._perf_tick(step["now"], step["spectrum"], timing, channels)
            entry.update(measured=c._perf_at != before, notices=list(notices))
        elif step["op"] == "status":
            clock[0] = step["now"]
            entry["status"] = clean(c._perf_status())
        elif step["op"] == "request":
            try:
                c._apply(dict(step["request"]))
                entry["error"] = None
            except ValueError as error:
                entry["error"] = str(error)
        elif step["op"] == "append":
            with py_audio.open("ab") as handle:
                handle.write(step["text"].encode("utf-8"))
        elif step["op"] == "running":
            c.state = "running" if step["value"] else "stopped"
        elif step["op"] == "reset":
            continue
        expected.append(entry)
    native_steps = [s for s in steps if s["op"] != "reset"]
    result = status_native(dict(audio_log=str(cpp_audio), stall_log=str(cpp_stall), running=True, steps=native_steps))
    assert result["ok"], result
    seen = {"status": 0, "notice": 0}
    for number, (want, got) in enumerate(zip(expected, result["steps"])):
        assert got["op"] == want["op"]
        if want["op"] == "status":
            status = clean(got["status"])
            status["log_path"] = want["status"]["log_path"]   # the temp folder spelling
            assert status == want["status"], (number, native_steps[number]["now"])
            seen["status"] += "history" in want["status"]
        elif want["op"] == "tick":
            assert (got["measured"], got["notices"]) == (want["measured"], want["notices"]), number
            seen["notice"] += bool(want["notices"])
        elif want["op"] == "request":
            assert got["error"] == want["error"], (number, native_steps[number]["request"])
    assert seen["status"] > 5
