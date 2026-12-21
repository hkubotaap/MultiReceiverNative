# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_usage.exe against app/usage_recorder.UsageRecorder: the call tracking, the daily logs, the stats and the alerts."""
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_usage.exe", NATIVE / "build" / "controller_usage.exe",
                        NATIVE / "build" / "Release" / "controller_usage.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_usage.exe is not built")
sys.path.insert(0, str(APP))

CSMS = ["A1", "B2", "C3", "日本局"]
AUDIO = ["Idle", "Playing", "Key required", "Replaying from start", "DQPSK", "Playing", "Playing"]
SECRET_STATUS = ["Idle", "Manual Key", "Current Key Verified", "Global Cache Hit", "Full Search Hit", "Search Miss", "Collecting"]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def call_dict(call):
    quality = call.reception
    reception = None if quality is None else [quality[k] for k in ("received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown", "max_gap_ms")]
    return dict(channel_id=call.channel_id, label=call.channel_label, frequency_hz=call.frequency_hz, started=call.started,
                last_open=call.last_open, csm=call.csm, user_code=call.user_code, encrypted=call.encrypted, key=call.key,
                verdict=call.verdict, reasons=list(call.reasons), rule_note=call.rule_note, ended=call.ended, alerted=call.alerted,
                key_estimated=call.key_estimated, data=call.data, level_sum=call.level_sum, level_count=call.level_count,
                crc_sum=call.crc_sum, crc_count=call.crc_count, reception=reception)


def columns_for(rng):
    from core.rf.channel_plan import BANDS
    columns = []
    groups = rng.choice([("CH",), ("3R", "3T"), ("CH", "3R")])
    for slot in range(rng.randint(3, 8)):
        columns.append(dict(channel_id=slot, number=slot + 1, group=rng.choice(groups),
                            frequency_hz=None if rng.random() < .15 else 351293750.0 + 12500.0 * slot))
    return columns


def write_files(directory, rng, columns):
    from app.usage_monitor import PermitRule, save_rules
    rules = []
    for csm in CSMS[:3] + [CSMS[3]]:
        if rng.random() < .2:
            continue
        for _ in range(rng.randint(1, 2)):
            column = rng.choice(columns)
            group = "" if column["group"] == "CH" else column["group"]
            ch = rng.choice(["", f"{group}{column['number']}", f"{group}{column['number']},{group}{rng.randint(1, 8)}",
                             f"{column['frequency_hz'] / 1e6:.5f}" if column["frequency_hz"] else ""])
            rules.append(PermitRule.parse(csm, rng.choice(["", "1,2", "3", "5,6,7"]), rng.choice(["", "5", "12345", "5,12345"]), ch,
                                          rng.choice(["", "ON", "OFF"]), rng.choice(["", "メモ", "a,b"]),
                                          registered=rng.choice(["", "2026-12-01"])))
    save_rules(directory / "permit_rules.csv", rules)
    (directory / "csm_alias.csv").write_text("# aliases\ncsm,alias\nA1,受付\nC3,\"倉庫, 東\"\n", encoding="utf-8")


def make_scenario(rng, columns):
    now = time.time() - 900
    steps = []
    state = {c["channel_id"]: dict(open=False, session=0, counts=[0] * 7, csm=None, sacch=None) for c in columns}
    for step_number in range(rng.randint(60, 120)):
        now += rng.choice([0.25, 0.4, 0.5, 0.9, 1.5, 2.2, 3.5])
        if rng.random() < .04:
            steps.append(dict(op="reload"))
        if rng.random() < .03:
            steps.append(dict(op="enable", value=rng.random() < .5))
        if rng.random() < .03:
            steps.append(dict(op="changed", now=now))
        channels = {}
        for column in columns:
            cid = column["channel_id"]
            s = state[cid]
            if rng.random() < .25:
                s["open"] = not s["open"]
                if s["open"] and rng.random() < .5:
                    s["csm"] = rng.choice(CSMS + [None, None])
                    s["sacch"] = rng.choice([None, dict(UserCode=rng.choice([1, 2, 3, 5, 9]), CallStat=rng.choice([0, 1, 2]))])
                    s["session"] += 1
                    s["counts"] = [0] * 7
            if rng.random() < .08:
                s["csm"] = rng.choice(CSMS + [None])
            if s["sacch"] is not None and rng.random() < .15:
                s["sacch"] = dict(UserCode=rng.choice([1, 2, 3, 5, 9, None]), CallStat=rng.choice([0, 1, 2, None]))
            view = dict(rx_status="OPEN" if s["open"] else "CLOSE", audio_status=rng.choice(AUDIO), csm=s["csm"], sacch=s["sacch"],
                        crc_percent=None if rng.random() < .2 else float(rng.randint(0, 100)),
                        secret_status=rng.choice(SECRET_STATUS), secret_key=rng.choice([0, 5, 12345, 7]),
                        signal_db=None if rng.random() < .3 else rng.uniform(0, 40))
            counts = s["counts"]
            counts[0] += rng.randint(0, 3)
            counts[1] += rng.randint(0, 1)
            counts[3] += rng.randint(0, 5)
            counts[4] = min(counts[3], counts[4] + rng.randint(0, 1))
            if rng.random() < .7:
                view["reception_quality"] = dict(session=f"s{cid}-{s['session']}", received=counts[0], lost=counts[1], loss_unknown=min(counts[0], counts[2]),
                                                 voice=counts[3], fec_bad=counts[4], unknown=counts[5], fec_unknown=counts[6],
                                                 max_gap_ms=rng.randint(0, 800), started=now - rng.uniform(0, 4), updated=now,
                                                 csm=s["csm"] or "")
            channels[str(cid)] = view
        steps.append(dict(op="feed", now=now, columns=columns, channels=channels, receiving=rng.random() > .05))
    steps.append(dict(op="loads", now=now, window=60))
    steps.append(dict(op="loads", now=now, window=1440))
    steps.append(dict(op="save_state"))
    steps.append(dict(op="finish"))
    return steps


def python_side(directory, steps, setup, monkeypatch):
    from core.pipeline.multi_stack_dashboard import ChannelView
    from app.usage_recorder import UsageRecorder
    from app.channel_column import Column
    clock = [0.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    notices = []
    recorder = UsageRecorder(lambda: directory, lambda title, body: notices.append(dict(title=title, body=body)), enabled=setup["enabled"],
                             notify_alerts=setup["notify_alerts"], cooldown_minutes=setup["cooldown"])
    recorder.load_rules()
    out = []
    for step in steps:
        notices.clear()
        entry = {"op": step["op"]}
        if step["op"] == "feed":
            clock[0] = step["now"]
            columns = [Column(c["channel_id"], c["number"], c["group"], c["frequency_hz"]) for c in step["columns"]]
            views = {int(cid): ChannelView(int(cid), **{k: v for k, v in view.items()}) for cid, view in step["channels"].items()}
            entry["alerts"] = [call_dict(c) for c in recorder.feed(views, columns, step["now"], receiving=step["receiving"])]
        elif step["op"] == "loads":
            import math
            entry["loads"] = [dict(channel_id=l.channel_id, now=l.now, average=l.average, peak=l.peak, low=l.low, peak_minute=l.peak_minute,
                                   calls=l.calls, noise=l.noise, minutes=[None if math.isnan(v) else float(v) for v in l.minutes])
                              for l in recorder.tracker.loads(step["now"], step["window"])]
            entry["labels"] = {str(k): v for k, v in recorder.labels.items()}
            entry["open"] = sorted(recorder.open_ids)
        elif step["op"] == "save_state":
            recorder.save_state()
        elif step["op"] == "finish":
            entry["ended"] = [call_dict(c) for c in recorder.finish_live_calls()]
        elif step["op"] == "enable":
            entry["changed"] = recorder.set_enabled(step["value"])
        elif step["op"] == "reload":
            rules, errors, changed = recorder.load_rules()
            entry.update(rules=len(rules), errors=errors, changed=len(changed))
        elif step["op"] == "changed":
            entry["value"] = recorder.rules_file_changed(step["now"])
        entry["notices"] = list(notices)
        out.append(entry)
    return recorder, out


def state_of(recorder):
    counts = dict(recorder.monitor.counts)
    return dict(live=[call_dict(c) for c in recorder.monitor.live()], history=[call_dict(c) for c in recorder.monitor.history()],
                counts=counts, stats={csm: list(v) for csm, v in recorder.stats.calls.items()}, aliases=recorder.aliases,
                noise_total=recorder.monitor.noise_total)


def normalized(value):
    """JSON round trip: tuples become lists, so the two sides compare as the JSON they are."""
    return json.loads(json.dumps(value, ensure_ascii=False))


@pytest.mark.parametrize("seed", range(8))
def test_matches_the_python_recorder(seed, tmp_path, monkeypatch):
    rng = random.Random(seed)
    columns = columns_for(rng)
    steps = make_scenario(rng, columns)
    setup = dict(enabled=True, notify_alerts=rng.random() < .8, cooldown=rng.choice([0, 1, 10]))
    python_dir, native_dir = tmp_path / "py", tmp_path / "cpp"
    python_dir.mkdir()
    native_dir.mkdir()
    write_files(python_dir, rng, columns)
    for name in ("permit_rules.csv", "csm_alias.csv"):
        shutil.copy(python_dir / name, native_dir / name)
    recorder, expected = python_side(python_dir, steps, setup, monkeypatch)
    # the "reload" step must read the same files in both: the files do not change during the scenario
    result = native(dict(data_dir=str(native_dir), steps=steps, **setup))
    assert result["ok"], result
    got = result["steps"]
    assert len(got) == len(expected)
    for number, (want, have) in enumerate(zip(expected, got)):
        for key in want:
            if key == "value":
                continue   # the stamp is a file time: only its use is compared below
            assert normalized(have[key]) == normalized(want[key]), (number, want["op"], key)
    state = state_of(recorder)
    for key in ("live", "history", "counts", "aliases", "noise_total"):
        assert normalized(result["state"][key]) == normalized(state[key]), key
    assert {csm: v for csm, v in result["state"]["stats"].items()} == normalized(state["stats"])
    py_logs = sorted((python_dir / "monitor").glob("usage_*.csv"))
    cpp_logs = sorted((native_dir / "monitor").glob("usage_*.csv"))
    assert [p.name for p in py_logs] == [p.name for p in cpp_logs]
    assert py_logs, "the scenario wrote no log"
    for left, right in zip(py_logs, cpp_logs):
        assert left.read_bytes() == right.read_bytes(), left.name
    import numpy as np
    with np.load(python_dir / "monitor" / "occupancy.npz") as a, np.load(native_dir / "monitor" / "occupancy.npz") as b:
        assert sorted(a.files) == sorted(b.files)
        for name in a.files:
            np.testing.assert_array_equal(a[name], b[name])
    py_stats = json.loads((python_dir / "monitor" / "radio_stats.json").read_text(encoding="utf-8")) if (python_dir / "monitor" / "radio_stats.json").exists() else None
    cpp_stats = json.loads((native_dir / "monitor" / "radio_stats.json").read_text(encoding="utf-8")) if (native_dir / "monitor" / "radio_stats.json").exists() else None
    assert py_stats == cpp_stats


def test_history_comes_back_after_a_restart(tmp_path, monkeypatch):
    rng = random.Random(100)
    columns = columns_for(rng)
    steps = make_scenario(rng, columns)
    directory = tmp_path / "data"
    directory.mkdir()
    write_files(directory, rng, columns)
    setup = dict(enabled=True, notify_alerts=False, cooldown=10)
    python_side(directory, steps, setup, monkeypatch)
    monkeypatch.undo()
    from app.usage_recorder import UsageRecorder
    restarted = UsageRecorder(lambda: directory, lambda *a: None)
    restarted.load_rules()
    restarted.restore_history()
    result = native(dict(data_dir=str(directory), steps=[], restore=True, **setup))
    assert result["ok"], result
    assert normalized(result["state"]["history"]) == normalized([call_dict(c) for c in restarted.monitor.history()])
    assert normalized(result["state"]["counts"]) == normalized(dict(restarted.monitor.counts))


def raw_steps(rng, steps, columns):
    """The same scenario as feed_raw steps: DQPSK targets on the column frequencies and a published spectrum."""
    from tests.test_controller_playing import spectrum
    frequencies = [c["frequency_hz"] for c in columns if c["frequency_hz"]]
    center = (min(frequencies) + max(frequencies)) / 2 if frequencies else 351.4e6
    bursts, sequence, mono, out = {}, 0, 5000.0, []
    for step in steps:
        if step["op"] != "feed":
            out.append(step)
            continue
        mono += rng.choice([0.1, 0.3, 0.6, 2.0])
        dqpsk = []
        for frequency in frequencies:
            if rng.random() < .5:
                bursts[frequency] = bursts.get(frequency, 0) + rng.choice([0, 0, 1, 2])
                state = dict(confirmed_bursts=bursts[frequency], burst_seconds=rng.choice([None, 0.2, 1.5, 6.0]))
                if rng.random() < .6:
                    state["burst_csm"] = rng.choice(CSMS)
                dqpsk.append([frequency + rng.choice([0, 0, 300, 1500]), state])
        if rng.random() < .7:
            sequence += 1
        shown = None if rng.random() < .1 else spectrum(rng, center, 800000.0, sequence)
        out.append(dict(step, op="feed_raw", mono=mono, dqpsk=dqpsk, spectrum=shown))
    return out


def python_raw(directory, steps, setup, monkeypatch):
    from dataclasses import replace
    from app.channel_column import Column
    from app.dqpsk_overlay import DqpskActivity, with_dqpsk
    from app.station_quality import ChannelLevels
    from core.pipeline.multi_stack_dashboard import ChannelView
    from app.usage_recorder import UsageRecorder
    clock = [0.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    notices = []
    recorder = UsageRecorder(lambda: directory, lambda title, body: notices.append(dict(title=title, body=body)), enabled=True,
                             notify_alerts=setup["notify_alerts"], cooldown_minutes=setup["cooldown"])
    recorder.load_rules()
    activity, channel_levels, out = DqpskActivity(), ChannelLevels(), []
    for step in steps:
        notices.clear()
        entry = {"op": step["op"]}
        if step["op"] == "feed_raw":
            clock[0] = step["now"]
            columns = [Column(c["channel_id"], c["number"], c["group"], c["frequency_hz"]) for c in step["columns"]]
            views = {int(cid): ChannelView(int(cid), **view) for cid, view in step["channels"].items()}
            timeline = with_dqpsk(views, columns, activity.update({f: s for f, s in step["dqpsk"]}, step["mono"]))
            levels = channel_levels.levels(step["spectrum"], columns)
            if levels:
                timeline = {cid: replace(view, signal_db=levels.get(cid)) if view.rx_status == "OPEN" and getattr(view, "signal_db", None) is None
                            else view for cid, view in timeline.items()}
            entry["alerts"] = [call_dict(c) for c in recorder.feed(timeline, columns, step["now"], receiving=step["receiving"])]
        elif step["op"] == "finish":
            entry["ended"] = [call_dict(c) for c in recorder.finish_live_calls()]
        entry["notices"] = list(notices)
        out.append(entry)
    return recorder, out


@pytest.mark.parametrize("seed", range(6))
def test_dqpsk_bursts_and_levels_are_fed_like_the_python_controller(seed, tmp_path, monkeypatch):
    rng = random.Random(500 + seed)
    columns = columns_for(rng)
    steps = [s for s in make_scenario(rng, columns) if s["op"] in ("feed", "finish")]
    steps = raw_steps(rng, steps, columns)
    setup = dict(enabled=True, notify_alerts=True, cooldown=0)
    python_dir, native_dir = tmp_path / "py", tmp_path / "cpp"
    python_dir.mkdir()
    native_dir.mkdir()
    write_files(python_dir, rng, columns)
    for name in ("permit_rules.csv", "csm_alias.csv"):
        shutil.copy(python_dir / name, native_dir / name)
    recorder, expected = python_raw(python_dir, steps, setup, monkeypatch)
    result = native(dict(data_dir=str(native_dir), steps=steps, **setup))
    assert result["ok"], result
    assert normalized(result["steps"]) == normalized(expected)
    state = state_of(recorder)
    assert normalized(result["state"]["history"]) == normalized(state["history"])
    assert any(call["data"] for call in result["state"]["history"]), "no DQPSK call was folded in"
    assert any(call["level_count"] for call in result["state"]["history"]), "no level was given"
    for left, right in zip(sorted((python_dir / "monitor").glob("usage_*.csv")), sorted((native_dir / "monitor").glob("usage_*.csv"))):
        assert left.read_bytes() == right.read_bytes(), left.name
