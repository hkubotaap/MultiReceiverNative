"""core.ui.watch_logic.NativeOccupancyTracker (C) against usage_monitor.OccupancyTracker (numpy)."""
import math
import random

import numpy as np
import pytest

from app import usage_monitor as um
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.occupancy_available(), reason="protocol_core has no occupancy functions")


def same_loads(got, want):
    assert len(got) == len(want)
    for a, b in zip(got, want):
        assert (a.channel_id, a.now, a.average, a.peak, a.low, a.peak_minute, a.calls, a.noise) == \
               (b.channel_id, b.now, b.average, b.peak, b.low, b.peak_minute, b.calls, b.noise)
        np.testing.assert_array_equal(np.asarray(a.minutes), np.asarray(b.minutes))


def drive(rng, steps, ids, reference, mine, start):
    now = start
    for step in range(steps):
        now += rng.choice((0.02, 0.1, 0.1, 0.1, 0.4, 0.9, 1.5, 5.0, 61.0, 0.0))
        opened = {cid for cid in ids + [999] if rng.random() < .25}
        confirmed = None if rng.random() < .2 else {cid for cid in opened if rng.random() < .5}
        if rng.random() < .01:
            reference.pause()
            mine.pause()
        reference.update(opened, now, confirmed)
        mine.update(opened, now, confirmed)
        if step % 37 == 0:
            window = rng.choice((1, 5, 30, 60, 240, 1440))
            same_loads(mine.loads(now, window), reference.loads(now, window))
    return now


def test_random_updates_match():
    rng = random.Random(71)
    for trial in range(12):
        ids = sorted(rng.sample(range(1, 98), rng.randrange(1, 12)))
        reference, mine = um.reference.OccupancyTracker(ids), native.NativeOccupancyTracker(ids)
        now = drive(rng, rng.choice((300, 1500)), ids, reference, mine, 1.7e9 + rng.random() * 1e5)
        assert mine.started_at == reference.started_at
        for window in (60, 1440):
            same_loads(mine.loads(now, window), reference.loads(now, window))


def test_long_runs_cross_hours_and_days():
    rng = random.Random(73)
    ids = [1, 2, 3]
    reference, mine = um.reference.OccupancyTracker(ids), native.NativeOccupancyTracker(ids)
    now = 1.7e9
    for _ in range(6000):
        now += rng.choice((0.5, 1.0, 1.0, 30.0))
        opened = {cid for cid in ids if rng.random() < .4}
        reference.update(opened, now, opened if rng.random() < .8 else set())
        mine.update(opened, now, opened if rng.random() < .8 else set())
    # the two drivers used different random draws for `confirmed`: replay exactly
    rng = random.Random(74)
    reference, mine = um.reference.OccupancyTracker(ids), native.NativeOccupancyTracker(ids)
    now = 1.7e9
    for _ in range(9000):
        now += rng.choice((0.5, 1.0, 1.0, 30.0, 900.0))
        opened = {cid for cid in ids if rng.random() < .4}
        confirmed = opened if rng.random() < .8 else set()
        reference.update(opened, now, confirmed)
        mine.update(opened, now, confirmed)
    for window in (60, 360, 1440):
        same_loads(mine.loads(now, window), reference.loads(now, window))


def test_save_and_load_match(tmp_path):
    rng = random.Random(77)
    ids = [3, 5, 8]
    reference, mine = um.reference.OccupancyTracker(ids), native.NativeOccupancyTracker(ids)
    now = drive(rng, 800, ids, reference, mine, 1.7e9)
    reference.save(tmp_path / "ref.npz")
    mine.save(tmp_path / "mine.npz")
    with np.load(tmp_path / "ref.npz") as a, np.load(tmp_path / "mine.npz") as b:
        assert sorted(a.files) == sorted(b.files)
        for name in a.files:
            np.testing.assert_array_equal(a[name], b[name])
            assert a[name].dtype == b[name].dtype
    fresh_ref, fresh_mine = um.reference.OccupancyTracker(ids), native.NativeOccupancyTracker(ids)
    assert fresh_ref.load(tmp_path / "ref.npz") and fresh_mine.load(tmp_path / "ref.npz")
    same_loads(fresh_mine.loads(now, 240), fresh_ref.loads(now, 240))
    other = native.NativeOccupancyTracker([1, 2])
    assert not other.load(tmp_path / "ref.npz")          # a different channel set
    assert not native.NativeOccupancyTracker(ids).load(tmp_path / "missing.npz")
