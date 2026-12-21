# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's gain comparison (controller_gain_compare.exe) against app/gain_compare.py: the schedule, the analysis of the windows, the files and the texts."""
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_gain_compare.exe", NATIVE / "build" / "controller_gain_compare.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_gain_compare.exe is not built")
sys.path.insert(0, str(APP))


def native(ops):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(ops=ops), ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def same(a, b, path=""):
    """JSON equality with a tolerance for the last bits of means (statistics.mean is exact; this side sums with compensation)."""
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            assert a == b, path
        else:
            assert math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12), (path, a, b)
    elif isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for key in a:
            same(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{path}[{i}]")
    else:
        assert a == b, (path, a, b)


def test_settings_parse_and_total_texts():
    from app import gain_compare as gc
    texts = ["自動, 20, 30, 40, 49", "auto,AGC, 20 dB ,20.0, 、30", "自動(AGC), 12.5", "x, 20", "20", "", "  ", "1e1, 10", "0, -0.0", "agc,自動"]
    ops, expected = [], []
    for text in texts:
        ops.append(dict(op="parse", text=text, dwell_min=5, rounds=2))
        try:
            labels = [s.label for s in gc.parse_settings(text)]
        except ValueError:
            labels = None
        try:
            gc.check_start(text)
            error, checked = None, len(gc.parse_settings(text))
        except ValueError as exc:
            error, checked = str(exc), None
        entry = dict(op="parse", labels=labels, total=gc.total_text(text, 5, 2), error=error)
        if checked is not None:
            entry["checked"] = checked
        expected.append(entry)
    result = native(ops)
    assert result["ok"], result
    for got, want in zip(result["results"], expected):
        assert {k: got[k] for k in want} == want


def test_the_run_steps_like_the_python_run():
    from app import gain_compare as gc
    rng = random.Random(3)
    ops, expected = [], []
    for case in range(6):
        text = rng.choice(["自動, 20, 30", "自動, 20", "10, 20, 30, 40"])
        dwell, rounds = rng.choice([30.0, 60.0, 300.0]), rng.randint(1, 3)
        run = gc.GainCompareRun(gc.check_start(text), dwell, rounds)
        steps, out, now, wall = [], [], 100.0, 1_700_000_000.0
        for _ in range(rng.randint(20, 60)):
            dt = rng.choice([1.0, 1.0, 5.0, 29.0, 61.0, 301.0])
            now += dt
            wall += dt
            if rng.random() < .05:
                steps.append(dict(stop=True, wall=wall))
                run.stop(wall)
                out.append(dict(finished=run.finished))
                continue
            floor = rng.choice([None, -90.5, -80.25])
            applied = run.tick(now, wall, floor)
            steps.append(dict(now=now, wall=wall, floor=floor))
            out.append(dict(applied=applied.label if applied else None, remaining=run.remaining(now),
                            progress=gc.progress_text(run, now) if run.current is not None else None, finished=run.finished))
        ops.append(dict(op="run", text=text, dwell=dwell, rounds=rounds, steps=steps))
        expected.append(dict(steps=out, windows=[dict(label=w.setting.label, start=w.start, end=w.end, floors=w.floors) for w in run.windows]))
    result = native(ops)
    assert result["ok"], result
    for got, want in zip(result["results"], expected):
        same(got["steps"], want["steps"], "steps")
        same(got["windows"], want["windows"], "windows")


def make_data(tmp_path, rng, windows):
    from app.usage_monitor import CallRecord, call_log_row, LOG_HEADER
    import csv
    monitor = tmp_path / "monitor"
    monitor.mkdir(parents=True)
    rows, edu = {}, tmp_path / "edu"
    stations = ["A1", "B2", "C3", "D4"]
    for window in windows:
        for _ in range(rng.randint(0, 14)):
            started = rng.uniform(window.start - 5, window.end - 5)
            seconds = rng.uniform(1, 40)
            hz = rng.choice([351293750, 351306250])
            csm = rng.choice(stations + [""])
            call = CallRecord(0, "CH 01", float(hz), started, started + seconds, csm or None, 1, False, None, ended=True,
                              level_sum=rng.uniform(0, 30), level_count=1, crc_sum=rng.uniform(40, 100), crc_count=1)
            if rng.random() < .1:
                call.level_count = 0
            day = time.strftime("%Y-%m-%d", time.localtime(started))
            rows.setdefault(day, []).append(call_log_row(call, started))
            if rng.random() < .85:
                folder = edu / time.strftime("%Y-%m-%d", time.localtime(started))
                folder.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(started + rng.choice([0, 0, 1, -2, 5])))
                name = f"{stamp}_000123_x_{hz + rng.choice([0, 0, 1, -1])}_{rng.randint(0, 99)}.jsonl"
                frames = rng.choice([3, 12, 40, 80])
                lines = [json.dumps(dict(type="frame", missed=rng.choice([0, 0, 1, 3, None, "x" if False else 0]))) for _ in range(frames)] + ["not json", json.dumps(dict(type="other"))]
                (folder / name).write_text("\n".join(lines), encoding="utf-8")
    for day, day_rows in rows.items():
        with (monitor / f"usage_{day}.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(LOG_HEADER)
            writer.writerows(day_rows)
            writer.writerow(["short"])
            writer.writerow(["bad-time", "1", "x", "", "A1", "", "", "", "", "", ""])


@pytest.mark.parametrize("seed", range(8))
def test_the_analysis_files_and_texts_match(seed, tmp_path):
    from app import gain_compare as gc
    rng = random.Random(2400 + seed)
    settings = gc.check_start(rng.choice(["自動, 20, 30", "自動, 20", "10, 20, 30, 40"]))
    base = time.time() - 4000
    windows = []
    for _ in range(rng.randint(2, 7)):
        setting = rng.choice(settings)
        start = base + 70 * len(windows) * 4
        windows.append(gc.Window(setting, start, start + rng.choice([120.0, 200.0, 280.0]), [rng.uniform(-100, -60) for _ in range(rng.randint(0, 4))]))
    make_data(tmp_path / "data", rng, windows)
    py_results = gc.analyze(tmp_path / "data", windows)
    py_dir, cpp_dir = tmp_path / "py_out", tmp_path / "cpp_out"
    gc.save_results(py_dir, windows, py_results)
    ops = [dict(op="analyze", data_dir=str(tmp_path / "data"), folder=str(cpp_dir), message="比較が終わりました。",
                windows=[dict(auto=w.setting.auto, gain_db=w.setting.gain_db, start=w.start, end=w.end, floors=w.floors) for w in windows])]
    result = native(ops)
    assert result["ok"], result
    got = result["results"][0]
    expected = [dict(label=r.label, calls=r.calls, level_db=r.level_db, loss_median=r.loss_median, loss_mean=r.loss_mean, crc_mean=r.crc_mean,
                     weak_share=r.weak_share, floor_dbfs=r.floor_dbfs, paired_csms=r.paired_csms, paired_loss_diff=r.paired_loss_diff) for r in py_results]
    same(got["results"], json.loads(json.dumps(expected)), "results")
    assert got["rows"] == gc.result_rows(py_results)
    assert got["best"] == gc.best_index(py_results)
    assert got["summary"] == gc.summary_text("比較が終わりました。", py_results, "@PATH@")
    py_files, cpp_files = sorted(py_dir.glob("*.csv")), sorted(cpp_dir.glob("*.csv"))
    assert len(py_files) == len(cpp_files) == 1
    assert cpp_files[0].read_bytes() == py_files[0].read_bytes()
    assert sum(r.calls for r in py_results) > 0 or seed in (1, 5)
