# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_occupancy.exe against usage_monitor.OccupancyTracker: the busy-time arithmetic and the .npz history file."""
import json
import math
from pathlib import Path
import random
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_occupancy.exe", NATIVE / "build" / "controller_occupancy.exe",
                        NATIVE / "build" / "Release" / "controller_occupancy.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_occupancy.exe is not built")
sys.path.insert(0, str(APP))


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def load_dict(load):
    return dict(channel_id=load.channel_id, now=load.now, average=load.average, peak=load.peak, low=load.low, peak_minute=load.peak_minute,
                calls=load.calls, noise=load.noise, minutes=[None if math.isnan(v) else float(v) for v in load.minutes])


def scenario(rng, ids, count):
    steps, now = [], 1.7e9 + rng.random() * 1e5
    for number in range(count):
        now += rng.choice((0.02, 0.1, 0.1, 0.4, 0.9, 1.5, 5.0, 61.0, 900.0, 0.0))
        opened = [cid for cid in ids + [999] if rng.random() < .25]
        confirmed = None if rng.random() < .2 else [cid for cid in opened if rng.random() < .5]
        if rng.random() < .01:
            steps.append(dict(op="pause"))
        steps.append(dict(op="update", now=now, open=opened, confirmed=confirmed))
        if number % 41 == 0:
            steps.append(dict(op="loads", now=now, window=rng.choice((1, 5, 30, 60, 240, 1440))))
    steps.append(dict(op="loads", now=now, window=60))
    steps.append(dict(op="loads", now=now, window=1440))
    steps.append(dict(op="started"))
    return steps, now


def python_run(tracker, steps):
    out = []
    for step in steps:
        entry = dict(op=step["op"])
        if step["op"] == "update":
            tracker.update(set(step["open"]), step["now"], None if step["confirmed"] is None else set(step["confirmed"]))
        elif step["op"] == "pause":
            tracker.pause()
        elif step["op"] == "loads":
            entry["loads"] = [load_dict(l) for l in tracker.loads(step["now"], step["window"])]
        elif step["op"] == "started":
            entry["at"] = tracker.started_at
        out.append(entry)
    return out


@pytest.mark.parametrize("seed", range(8))
def test_matches_the_python_tracker(seed):
    from app import usage_monitor as um
    rng = random.Random(seed)
    ids = sorted(rng.sample(range(1, 98), rng.randrange(1, 12)))
    steps, _ = scenario(rng, ids, rng.choice((300, 1500)))
    tracker = um.reference.OccupancyTracker(ids)
    expected = python_run(tracker, steps)
    result = native(dict(channel_ids=ids, steps=steps))
    assert result["ok"], result
    assert json.loads(json.dumps(result["steps"])) == json.loads(json.dumps(expected))


def test_long_runs_cross_hours_and_days():
    from app import usage_monitor as um
    rng = random.Random(74)
    ids = [1, 2, 3]
    steps, now = [], 1.7e9
    for _ in range(9000):
        now += rng.choice((0.5, 1.0, 1.0, 30.0, 900.0))
        opened = [cid for cid in ids if rng.random() < .4]
        steps.append(dict(op="update", now=now, open=opened, confirmed=opened if rng.random() < .8 else []))
    steps += [dict(op="loads", now=now, window=w) for w in (60, 360, 1440)]
    expected = python_run(um.reference.OccupancyTracker(ids), steps)
    result = native(dict(channel_ids=ids, steps=steps))
    assert result["steps"][-3:] == json.loads(json.dumps(expected))[-3:]


def test_the_history_files_read_each_other(tmp_path):
    from app import usage_monitor as um
    rng = random.Random(77)
    ids = [3, 5, 8]
    steps, now = scenario(rng, ids, 800)
    reference = um.reference.OccupancyTracker(ids)
    python_run(reference, steps)
    reference.save(tmp_path / "ref.npz")                      # compressed, by numpy
    follow = [dict(op="save", path=str(tmp_path / "mine.npz")), dict(op="loads", now=now, window=240)]
    result = native(dict(channel_ids=ids, steps=steps + follow))
    assert result["ok"] and result["steps"][-2]["ok"]
    with np.load(tmp_path / "ref.npz") as a, np.load(tmp_path / "mine.npz") as b:   # the file this side wrote
        assert sorted(a.files) == sorted(b.files)
        for name in a.files:
            np.testing.assert_array_equal(a[name], b[name])
            assert a[name].dtype == b[name].dtype, name
            assert a[name].shape == b[name].shape, name
    fresh = um.reference.OccupancyTracker(ids)
    assert fresh.load(tmp_path / "mine.npz")                 # numpy reads the file written here
    again = um.reference.OccupancyTracker(ids)
    assert again.load(tmp_path / "ref.npz")                  # the one-minute "now" share is not part of the file
    read = native(dict(channel_ids=ids, steps=[dict(op="load", path=str(tmp_path / "ref.npz")), dict(op="loads", now=now, window=240)]))
    assert read["steps"][0]["ok"]                            # this side reads numpy's compressed file
    assert read["steps"][1]["loads"] == json.loads(json.dumps([load_dict(l) for l in again.loads(now, 240)]))
    other = native(dict(channel_ids=[1, 2], steps=[dict(op="load", path=str(tmp_path / "ref.npz"))]))
    assert not other["steps"][0]["ok"]                       # another channel set
    missing = native(dict(channel_ids=ids, steps=[dict(op="load", path=str(tmp_path / "missing.npz"))]))
    assert not missing["steps"][0]["ok"]
