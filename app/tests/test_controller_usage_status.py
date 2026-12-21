# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's usage session (controller_usage.exe) against a Python Controller: the `usage` status (calls, congestion and rules tabs) and the usage_* requests."""
import json
from pathlib import Path
import random
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))
import test_controller_usage as base  # noqa: E402

pytestmark = pytest.mark.skipif(base.EXE is None, reason="controller_usage.exe is not built")


class Supervisor:
    process_views = []
    options = {}
    exit_message = ""
    aggregator = None

    def start(self):
        pass

    def stop(self):
        pass

    def poll(self, timeout):
        pass


def make_controller(columns):
    from core.ui.controller import Controller, Preferences
    from core.ui.replay import Channel
    from core.ui.sleep_prevention import SleepInhibitor
    c = Controller(APP, preferences=Preferences(memory=True), sleep_inhibitor=SleepInhibitor(supported=False),
                   factory=lambda *a, **kw: Supervisor(), holder_check=lambda: [])
    c.channels = [Channel(col["channel_id"], col["number"], col["group"], col["frequency_hz"] or 0.0) for col in columns]
    return c


def positions(rng, status):
    rows = len(status.get("live_calls", [])) + len(status.get("history", []))
    return sorted(rng.sample(range(rows), min(rows, rng.randint(0, 3)))) if rows else []


def strip_ids(status):
    """Row ids are object ids: replace each by the row's position."""
    status = json.loads(json.dumps(status))
    number = 0
    for key in ("live_calls", "history"):
        for row in status.get(key, []):
            row["id"] = number
            number += 1
    return status


def view_request(rng):
    tab = rng.choice(["calls", "calls", "congestion", "rules", "quality", "sync"])
    return dict(action="usage_view", open=True, tab=tab, filter=rng.choice(["all", "alerts", "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM"]),
                range=rng.choice([15, 60, 360, 1440]), sort=rng.choice(["average", "now", "channel"]), active_only=rng.random() < .6,
                days=rng.choice([1, 7, 30]), group=rng.choice(["csm", "ch"]), metric=rng.choice(["loss", "fec", "valid", "crc"]),
                search=rng.choice(["", "a1", "日本局 c3", "ch 0", "  B2　"]), min_calls=rng.choice([0, 0, 1, 3]), measured_only=rng.random() < .3,
                shared_axis=rng.random() < .5, shared_level=rng.random() < .5, selected=rng.choice([None, "A1", "C3", "CH 01"]),
                sync_days=rng.choice([1, 7, 30]))


def script_for(rng, columns, c, clock, out_dir):
    """Run the scenario on the Python controller; return the script (steps for both sides) and the Python results."""
    from app.channel_column import Column
    from core.pipeline.multi_stack_dashboard import ChannelView
    steps, results = [], []
    feeds = base.make_scenario(rng, columns)
    feeds = [s for s in feeds if s["op"] == "feed"]
    last_status = {}
    now = 0.0
    cols = [Column(col["channel_id"], col["number"], col["group"], col["frequency_hz"]) for col in columns]

    def run(step):
        nonlocal last_status, now
        steps.append(step)
        entry = dict(op=step["op"])
        if step["op"] == "feed":
            clock[0] = now = step["now"]
            views = {int(cid): ChannelView(int(cid), **view) for cid, view in step["channels"].items()}
            c.usage.feed(views, cols, step["now"], receiving=step["receiving"])
        elif step["op"] == "status":
            clock[0] = step["now"]
            entry["status"] = last_status = c._usage_status()
        elif step["op"] == "select_rows":
            rows = list(last_status.get("live_calls", [])) + list(last_status.get("history", []))
            c._apply(dict(action="usage_select", ids=[rows[p]["id"] for p in step["positions"] if p < len(rows)]))
        elif step["op"] == "request":
            request = json.loads(json.dumps(step["request"]).replace("@OUT@", str(out_dir).replace("\\", "/")))
            if "position" in request:   # a row of the last status, by position (the ids are object ids)
                rows = list(last_status.get("live_calls", [])) + list(last_status.get("history", []))
                position = request.pop("position")
                request["id"] = rows[position]["id"] if 0 <= position < len(rows) else -1
            try:
                c._apply(request)
                entry["error"] = None
            except ValueError as error:
                entry["error"] = str(error)
            entry["message"] = c.message
        results.append(entry)

    for number, feed in enumerate(feeds):
        run(feed)
        if number % rng.randint(3, 8) != 0:
            continue
        status_at = dict(op="status", now=feed["now"], mono=1.0 + number)
        run(dict(op="request", request=view_request(rng)))
        run(status_at)
        tab = c.usage_view["tab"] if c.usage_view else None
        if tab == "calls":
            run(dict(op="select_rows", positions=positions(rng, last_status)))
            run(dict(status_at))
            choice = rng.choice(["add", "edit", "delete", "merge", "bulk", "bulk_apply", "save", "reload", "reset", "report", "toggle", "play", "none"])
            permit = last_status.get("permit", {})
            if choice == "add" and permit.get("add"):
                cells = list(permit["add"])
                if rng.random() < .5:
                    cells[1] = rng.choice(["", "1,2", "9"])
                run(dict(op="request", request=dict(action="usage_rule_add", cells=cells)))
            elif choice in ("edit", "delete") and permit.get("rows"):
                index = rng.randrange(len(permit["rows"]))
                cells = list(permit["rows"][index]["edit"])
                cells[1] = rng.choice(["", "7", cells[1]])
                run(dict(op="request", request=dict(action=f"usage_rule_{choice}", index=index, cells=cells)))
            elif choice == "merge" and permit.get("add"):
                run(dict(op="request", request=dict(action="usage_rule_merge", cells=list(permit["add"]))))
            elif choice == "bulk":
                run(dict(op="request", request=dict(action="usage_bulk_open")))
                run(dict(status_at))
                bulk = last_status.get("bulk")
                if bulk and rng.random() < .8:
                    rows = []
                    for row in bulk["rows"]:
                        action = rng.choice([a for _label, a in row["actions"]] + [row["default"]])
                        edits = list(row["cells"][action])
                        rows.append(dict(action=action, cells=edits))
                    run(dict(op="request", request=dict(action="usage_bulk_apply", rows=rows, fields=[rng.random() < .8 for _ in range(4)])))
                run(dict(op="request", request=dict(action="usage_bulk_close")))
            elif choice == "save":
                rows = [list(row) for row in c._rules_view()["rows"]]
                if rows and rng.random() < .5:
                    rows[0][1] = rng.choice(["3", "x"])
                    rows.append(["", "", "", "", "", "", None])
                run(dict(op="request", request=dict(action="usage_rules_save", rows=rows)))
            elif choice == "report":
                preset = rng.choice(["今日", "昨日", "直近7日", "今月", "先月", "期間を指定", "bogus"])
                run(dict(op="request", request=dict(action="usage_report", open=True, preset=preset, first=rng.choice(["2026-12-01", "2026-12-0x"]), last="2026-12-11")))
                run(dict(status_at))
                if rng.random() < .6:
                    kind = rng.choice(["csv", "csv", "html", "pdf"])
                    run(dict(op="request", request=dict(action="usage_report_export", path="@OUT@/report" + rng.choice(["", ".csv", ".CSV"]), format=kind)))
                run(dict(op="request", request=dict(action="usage_report", open=rng.random() < .5)))
            elif choice == "toggle":
                request = dict(action="usage")
                for key, value in (("enabled", rng.choice([True, False, True])), ("notify", rng.choice([True, False])), ("cooldown", rng.choice([0, 5, 241, "x"]))):
                    if rng.random() < .5:
                        request[key] = value
                run(dict(op="request", request=request))
            elif choice == "play":
                rows = list(last_status.get("live_calls", [])) + list(last_status.get("history", []))
                run(dict(op="request", request=dict(action="usage_play", position=-1 if not rows or rng.random() < .3 else 0)))
            elif choice == "reload":
                run(dict(op="request", request=dict(action="usage_rules_reload")))
            elif choice == "reset":
                run(dict(op="request", request=dict(action="usage_reset")))
                run(dict(op="select_rows", positions=[]))   # Python's id() of a freed call can be reused by a new one: forget the selection
            run(dict(status_at))
        else:
            run(dict(status_at))
    return steps, results


@pytest.mark.parametrize("seed", range(10))
def test_the_usage_status_and_requests_match_the_python_controller(seed, tmp_path, monkeypatch):
    rng = random.Random(900 + seed)
    columns = base.columns_for(rng)
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    c = make_controller(columns)
    python_dir = Path(c.usage.data_dir_of())
    base.write_files(python_dir, rng, columns)
    c._reload_rules()
    monkeypatch.setattr("os.startfile", lambda path: None, raising=False)
    native_dir = tmp_path / "cpp"
    native_dir.mkdir()
    (python_dir / "monitor").mkdir(exist_ok=True)
    (native_dir / "monitor").mkdir()
    for back in (0, 1, 3, 12):   # the 通話の頭 summary logs
        day = time.strftime("%Y-%m-%d", time.localtime(clock[0] - back * 86400))
        lines = [json.dumps(dict(t=round(clock[0] - back * 86400 - rng.uniform(0, 80000), 3), freq=int(351293750 + 12500 * rng.randrange(4)), csm="A1",
                                 kind=rng.choice(["csm", "csm", "crc_fail", "noise", "none"]), errors=None, mid=rng.choice([0, 1, 2]), mid_csm=rng.random() < .5,
                                 sec=1.5)) for _ in range(rng.randint(3, 30))] + ["not json", json.dumps(dict(kind="bogus", t=1))]
        for folder in (python_dir, native_dir):
            (folder / "monitor" / f"sync_{day}.jsonl").write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    out_python, out_native = tmp_path / "out_py", tmp_path / "out_cpp"
    for name in ("permit_rules.csv", "csm_alias.csv"):
        (native_dir / name).write_bytes((python_dir / name).read_bytes())
    steps, expected = script_for(rng, columns, c, clock, out_python)
    steps.insert(0, dict(op="request", request=dict(action="usage_rules_reload")))   # the Python controller reloaded the files above
    steps = json.loads(json.dumps(steps).replace("@OUT@", str(out_native).replace("\\", "/")))
    result = base.native(dict(data_dir=str(native_dir), steps=steps, enabled=True, notify_alerts=True, cooldown=10))
    assert result["ok"], result
    got = [s for s in result["steps"][1:]]
    assert len(got) == len(expected)
    statuses = 0
    for number, (want, have) in enumerate(zip(expected, got)):
        if want["op"] == "request":
            assert have["error"] == want["error"], (number, steps[number + 1]["request"])
            if want["error"] is None and steps[number + 1]["request"]["action"] in ("usage_play", "usage_report_export"):   # the others leave Controller.message alone
                assert have["message"].replace(str(out_native).replace("/", chr(92)), "OUT") == want["message"].replace(str(out_python).replace("/", chr(92)), "OUT"), (number, steps[number + 1]["request"])
        if want["op"] == "status":
            statuses += 1
            text = json.dumps(strip_ids(have["status"]), ensure_ascii=False).replace(json.dumps(str(native_dir))[1:-1], json.dumps(str(python_dir))[1:-1])
            assert json.loads(text) == strip_ids(want["status"]), (number, steps[number + 1])
    assert statuses > 5
    for left in sorted(out_python.glob("*.csv")) if out_python.exists() else []:
        assert (out_native / left.name).read_bytes() == left.read_bytes(), left.name
    assert sorted(p.name for p in out_python.glob("*")) == sorted(p.name for p in out_native.glob("*")) if out_python.exists() else True
    py_rules = (python_dir / "permit_rules.csv").read_bytes()
    assert (native_dir / "permit_rules.csv").read_bytes() == py_rules


def test_find_recording_matches(tmp_path):
    from app.usage_monitor import CallRecord, find_recording
    rng = random.Random(7)
    started = time.time() - 40
    for day in {time.strftime("%Y-%m-%d", time.localtime(started + k)) for k in (-100, 0, 100)}:
        (tmp_path / "raw" / day).mkdir(parents=True)
    names = []
    for _ in range(40):
        at = started + rng.uniform(-8, 12)
        frequency = rng.choice([351293750, 351306250])
        name = time.strftime("%Y%m%d_%H%M%S", time.localtime(at)) + "_%06d_%d_x.t98raw" % (rng.randrange(1000000), frequency)
        folder = tmp_path / "raw" / time.strftime("%Y-%m-%d", time.localtime(at))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
        names.append(name)
    (tmp_path / "raw" / time.strftime("%Y-%m-%d", time.localtime(started)) / "note.txt").write_text("x")
    steps, expected = [], []
    for _ in range(60):
        frequency = rng.choice([None, 351293750.0, 351306250.0, 351300000.0])
        data = rng.random() < .1
        begin = started + rng.uniform(-2, 4)
        end = begin + rng.uniform(0, 6)
        call = CallRecord(0, "CH 01", frequency, begin, end, data=data)
        found = find_recording(tmp_path, call)
        expected.append(str(found) if found else "")
        steps.append(dict(op="find_recording", dir=str(tmp_path), data=data, frequency_hz=frequency, started=begin, last_open=end))
    result = base.native(dict(data_dir=str(tmp_path), steps=steps))
    assert result["ok"], result
    got = [step["path"] for step in result["steps"]]
    assert [Path(p).name if p else "" for p in got] == [Path(p).name if p else "" for p in expected]
    assert any(expected), "no recording matched"
