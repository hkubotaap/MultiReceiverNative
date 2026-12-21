# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Fast clip cut: a nearby transmitter's clipping takes the gain down within ~0.1 s, not at the next 1 s window."""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from core.rf.auto_gain import AutoGainController, FAST_CLIP_FRACTION, OVERLOAD_CLIP_FRACTION


def test_fast_clip_steps_like_a_clip_window_and_remembers_the_gain_for_restore():
    controller = AutoGainController(44.0, 0.0, 49.6)
    assert controller.fast_clip() == 36.0
    assert controller.decision == "clip"
    assert controller.restore_target_db == 44.0
    assert controller.fast_clip() == 28.0
    assert controller.restore_target_db == 44.0          # the gain from before the first cut


def test_fast_clip_at_the_bottom_of_the_range_does_nothing():
    controller = AutoGainController(0.0, 0.0, 49.6)
    assert controller.fast_clip() is None
    assert controller.decision == "limit"


def test_fast_threshold_is_never_more_sensitive_than_the_one_second_window():
    # The clipped samples that trip a 0.1 s check alone already exceed a 1 s window's threshold.
    assert FAST_CLIP_FRACTION * 0.1 >= OVERLOAD_CLIP_FRACTION * 1.0


backend = pytest.importorskip("std_t98_30ch_multi_rf_backend", exc_type=ImportError)


class Ticks:
    def __init__(self, ticks):
        self.ticks = ticks

    def wait(self, _timeout):
        self.ticks -= 1
        return self.ticks < 0

    def set(self):
        self.ticks = -1


class FakeMeter:
    def __init__(self, readings):
        self.readings = iter(readings)
        self.resets = 0

    def fast_snapshot(self):
        return next(self.readings)

    def reset(self):
        self.resets += 1


def make_tb(monkeypatch, tmp_path, readings, clock, auto=True, hw_agc=False):
    monkeypatch.setattr(backend, "_gain_log_path", lambda: str(tmp_path / "gain.log"))
    monkeypatch.setattr(backend, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time,
                                                         strftime=time.strftime, localtime=time.localtime))
    tb = backend.test3.__new__(backend.test3)
    tb._gain_lock = threading.RLock()
    tb._gain_stop = Ticks(len(readings))
    tb._level_meter = FakeMeter(readings)
    tb._auto_gain = auto
    tb._hw_agc = hw_agc
    tb._gain_controller = AutoGainController(44.0, 0.0, 49.6)
    tb._current_gain = tb._reference_gain = 44.0
    tb._base_squelch = -100.0
    tb.simple_squelch = []
    written = []
    tb._source = SimpleNamespace(is_hackrf=False, has_agc=True, set_gain=lambda channel, gain: written.append(gain))
    return tb, written


def test_clipping_cuts_at_once_then_waits_for_the_new_gain_to_show(monkeypatch, tmp_path):
    clock = [100.0]
    readings = [0.0, 0.05, 0.05, 0.05, 0.05]

    tb, written = make_tb(monkeypatch, tmp_path, readings, clock)
    original = tb._level_meter.fast_snapshot

    def advancing():
        clock[0] += 0.1
        return original()

    tb._level_meter.fast_snapshot = advancing
    tb.run_fast_clip()
    # 0.05 at t=100.2 cuts; t=100.3/100.4 are inside the settle time; t=100.5 cuts again.
    assert written == [36.0, 28.0]
    assert tb._fast_cut_from == 44.0
    assert tb._level_meter.resets == 2
    assert tb.squelch_threshold == pytest.approx(-100.0 - 16.0)   # the squelch follows the gain
    log = (tmp_path / "gain.log").read_text(encoding="utf-8")
    assert "clip_fast 44->36dB clip=5.00%" in log and "clip_fast 36->28dB" in log


def test_short_light_clipping_and_other_modes_leave_the_gain_alone(monkeypatch, tmp_path):
    for kwargs in ({}, {"auto": False}, {"hw_agc": True}):
        clock = [100.0]
        readings = [FAST_CLIP_FRACTION / 2, None] if not kwargs else [0.5, 0.5]
        tb, written = make_tb(monkeypatch, tmp_path, readings, clock, **kwargs)
        tb.run_fast_clip()
        assert written == []


def test_the_next_one_second_report_carries_the_fast_cut(monkeypatch):
    from test_gain_state_backend import run_loop

    def fast_cut_happened(tb):
        tb._fast_cut_from = 38.0      # the gain was 38 dB before a fast cut to 30 dB
    states = run_loop(monkeypatch, [(-30.0, 0.0), (-30.0, 0.0)], setup=fast_cut_happened)
    assert [s["decision"] for s in states] == ["clip", "hold"]
    assert [s["step_db"] for s in states] == [-8.0, 0.0]


def test_level_meter_fast_window_and_reset():
    meter = backend._InputLevelMeter()
    samples = np.full(1600, 0.1 + 0.1j, dtype=np.complex64)
    samples[:160] = 1.0 + 0j                       # 10% clipped
    meter.work([samples], [])
    assert meter.fast_snapshot() == pytest.approx(0.1)
    assert meter.fast_snapshot() is None           # read and cleared
    meter.work([samples], [])
    meter.reset()
    assert meter.fast_snapshot() is None
    assert meter.snapshot() is None                # the 1 s window restarts too


def _numpy_meter():
    meter = backend._InputLevelMeter()
    meter._lib = None                               # the NumPy reference
    return meter


@pytest.mark.parametrize("seed", range(4))
def test_level_meter_in_c_matches_numpy(seed):
    """lm_measure (chanbank.dll level_meter.c): same samples taken, same clip and sample counts;
    the power differs by float32 rounding only (NumPy squares a float32 hypot)."""
    meter = backend._InputLevelMeter()
    if meter._lib is None:
        pytest.skip("chanbank.dll without lm_measure")
    reference = _numpy_meter()
    rng = np.random.default_rng(seed)
    for _ in range(60):
        n = int(rng.choice([0, 1, 15, 16, 17, 8191, 8192 * 16 + 5, int(rng.integers(1, 200000))]))
        scale = rng.choice([1e-4, .05, .5, 1.2])
        samples = (rng.normal(0, scale, n) + 1j * rng.normal(0, scale, n)).astype(np.complex64)
        if n and rng.random() < .3:
            samples[rng.integers(0, n, 5)] = rng.choice([0.98, -0.98, 0.9799999, 1.0]) + 0.98j
        meter.work([samples], [])
        reference.work([samples], [])
    assert (meter._clipped, meter._count, meter._fast_clipped, meter._fast_count) == \
           (reference._clipped, reference._count, reference._fast_clipped, reference._fast_count)
    assert meter._power == pytest.approx(reference._power, rel=1e-6)
    level, clipped = meter.snapshot()
    ref_level, ref_clipped = reference.snapshot()
    assert clipped == ref_clipped and level == pytest.approx(ref_level, abs=1e-5)


def test_front_end_measures_what_it_takes():
    """With the C front end the meter is no block: the front end hands it each chunk it runs."""
    from core.rf.frontend_block import FrontEndBlock
    from core.rf import frontend
    if not frontend.available():
        pytest.skip("C front end not built")
    meter = backend._InputLevelMeter()
    reference = _numpy_meter()
    taps = np.ones(64, dtype=np.float32) / 64
    block = FrontEndBlock(32, taps, 1, 1, None, None, list(range(8)), 400000.0, batch_seconds=0.01)
    block.level_meter = meter
    rng = np.random.default_rng(9)
    samples = ((rng.normal(0, .4, 40000) + 1j * rng.normal(0, .4, 40000))).astype(np.complex64)
    for start in range(0, len(samples), 3000):
        block.feed(0, samples[start:start + 3000])
    taken = len(samples) - block._queued_count
    for start in range(0, taken, block.batch_in):
        reference.measure(samples[start:start + block.batch_in])
    assert (meter._clipped, meter._count) == (reference._clipped, reference._count) and meter._count > 0
    assert meter._power == pytest.approx(reference._power, rel=1e-6)
