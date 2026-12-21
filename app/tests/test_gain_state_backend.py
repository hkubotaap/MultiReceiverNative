# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The RF backend's auto-gain loop reports each second's level, gain and decision (ゲインの動き)."""
from types import SimpleNamespace

import pytest

pytest.importorskip("gnuradio.gr")

import std_t98_30ch_multi_rf_backend as backend  # noqa: E402
from core.rf.auto_gain import AutoGainController  # noqa: E402


class OneTick:
    """_gain_stop stand-in: lets the loop run ``ticks`` times."""

    def __init__(self, ticks):
        self.ticks = ticks

    def wait(self, _timeout):
        self.ticks -= 1
        return self.ticks < 0

    def set(self):
        self.ticks = -1


def run_loop(monkeypatch, measurements, auto=True, hw_agc=False, device_gains=(), correlator=None, setup=None):
    published = []

    class Publisher:
        def __init__(self, *args):
            pass

        def publish(self, payload_dict):
            published.append(payload_dict)

        def close(self):
            pass

    monkeypatch.setattr("core.pipeline.runtime_status.StatusPublisher", Publisher)
    tb = backend.test3.__new__(backend.test3)
    import threading
    tb._gain_lock = threading.RLock()
    tb._gain_stop = OneTick(len(measurements))
    readings = iter(measurements)
    tb._level_meter = SimpleNamespace(snapshot=lambda: next(readings))
    tb._auto_gain = auto
    tb._hw_agc = hw_agc
    tb._gain_controller = AutoGainController(30.0, 0.0, 49.6)
    tb._current_gain = tb._reference_gain = 30.0
    tb._base_squelch = -60.0
    tb.simple_squelch = []
    tb.num_channels = 97
    tb.config = SimpleNamespace(sdr=SimpleNamespace(agc=False))
    picked = iter(device_gains)
    tb._source = SimpleNamespace(is_hackrf=False, has_agc=True, set_gain=lambda channel, gain: None,
                                 read_gain=lambda: next(picked, None))
    tb.sync_word_corr = correlator if correlator is not None else object()
    tb._apply_squelch()
    if setup:
        setup(tb)
    tb.run_auto_gain()
    return [p["gain_state"] for p in published if "gain_state" in p]


def test_each_second_reports_level_gain_decision_and_squelch(monkeypatch):
    states = run_loop(monkeypatch, [(-30.0, 0.0), (-5.0, 0.01), None, (-15.0, 0.0)])
    assert [s["seq"] for s in states] == [1, 2, 3]                     # no report without a measurement
    assert [s["decision"] for s in states] == ["hold", "clip", "hot"]
    assert [s["gain_db"] for s in states] == [30.0, 22.0, 18.0]
    assert [s["step_db"] for s in states] == [0.0, -8.0, -4.0]
    assert states[1]["restore_to"] == 30.0 and states[1]["clip"] == 0.01
    assert [s["squelch_db"] for s in states] == [-60.0, -68.0, -72.0]   # the squelch follows the gain
    assert not states[0]["hw_agc"] and states[0]["auto"]


def test_hardware_agc_reports_the_gain_the_tuner_picked(monkeypatch):
    """In AGC mode the device sets the gain; set_gain() writes nothing, so the
    loop reads it back -- otherwise the graph and the squelch keep our value."""
    states = run_loop(monkeypatch, [(-30.0, 0.0), (-30.0, 0.0)], auto=False, hw_agc=True,
                      device_gains=[40.0, 20.0])
    assert [s["gain_db"] for s in states] == [40.0, 20.0]
    assert [s["step_db"] for s in states] == [10.0, -20.0]
    assert [s["squelch_db"] for s in states] == [-50.0, -70.0]   # base -60 + (gain - 30)
    assert all(state["hw_agc"] and not state["auto"] for state in states)


def gain_flowgraph(has_agc=True, device_gain=36.0):
    """A test3 stub with just what set_gain_control touches."""
    import threading

    tb = backend.test3.__new__(backend.test3)
    tb._gain_lock = threading.RLock()
    tb.replay = tb.remote_iq = None
    tb._current_gain = tb._reference_gain = 30.0
    tb._base_squelch = -60.0
    tb.simple_squelch = []
    tb.sync_word_corr = object()
    tb._auto_gain = False
    tb._hw_agc = False
    tb._gain_controller = AutoGainController(30.0, 0.0, 49.6)
    modes, written = [], []
    tuner = {"gain": 30.0}   # like a tuner: its AGC sets the gain; leaving AGC keeps it until the next write

    def set_mode(channel, on):
        modes.append(on)
        if on:
            tuner["gain"] = device_gain

    def write(channel, gain):
        written.append(gain)
        if not (modes and modes[-1]):
            tuner["gain"] = gain
    tb._source = SimpleNamespace(is_hackrf=False, has_agc=has_agc, set_gain_mode=set_mode, set_gain=write,
                                 read_gain=lambda: tuner["gain"])
    return tb, modes, written


def test_set_gain_control_picks_manual_the_tuner_agc_or_our_controller():
    tb, modes, written = gain_flowgraph()
    tb.set_gain_control(False, 44.0)
    assert modes[-1] is False and written[-1] == 44.0
    assert not tb._auto_gain and not tb._hw_agc
    assert tb.squelch_threshold == -46.0            # -60 + 44 - 30

    tb.set_gain_control(True, 44.0)                 # the device's own AGC
    assert modes[-1] is True and tb._hw_agc and not tb._auto_gain

    tb.set_gain_control(True, 44.0, hardware_agc=False)
    assert modes[-1] is False and tb._auto_gain and not tb._hw_agc
    assert tb._current_gain == 36.0                 # picked up where the AGC left it


def test_a_device_without_an_agc_always_uses_our_controller():
    tb, modes, _written = gain_flowgraph(has_agc=False)
    tb.set_gain_control(True, 44.0)
    assert modes[-1] is False and tb._auto_gain and not tb._hw_agc


def test_manual_gain_still_reports_the_level(monkeypatch):
    states = run_loop(monkeypatch, [(-12.0, 0.0)], auto=False)
    assert states[0]["decision"] is None and states[0]["gain_db"] == 30.0 and states[0]["rms_dbfs"] == -12.0


class BusyChannel:
    """sync_word_corr stand-in: one channel gains 12 sync words per read (a call in progress)."""

    def __init__(self, busy_reads):
        self.busy_reads = busy_reads
        self.counts = [0, 0]

    @property
    def sync_detect_count(self):
        if self.busy_reads > 0:
            self.busy_reads -= 1
            self.counts[1] += 12
        return list(self.counts)


def test_call_hold_keeps_the_gain_while_a_channel_carries_a_call(monkeypatch):
    import itertools
    import time as time_module
    clock = itertools.count()
    monkeypatch.setattr(time_module, "monotonic", lambda: float(next(clock)))
    quiet = [(-40.0, 0.0)] * 6
    states = run_loop(monkeypatch, quiet, correlator=BusyChannel(busy_reads=6),
                      setup=lambda tb: tb.set_auto_gain_options(True, 40.0))
    assert [s["call"] for s in states] == [False] + [True] * 5     # the first read only sets the baseline
    assert [s["decision"] for s in states] == ["quiet_wait", "quiet_wait", "call_hold", "call_hold",
                                               "call_hold", "call_hold"]
    assert all(s["gain_db"] == 30.0 and s["call_hold"] and s["ceiling_db"] == 40.0 for s in states)


def test_without_call_hold_a_call_does_not_stop_the_climb(monkeypatch):
    states = run_loop(monkeypatch, [(-40.0, 0.0)] * 3, correlator=BusyChannel(busy_reads=3))
    assert states[-1]["decision"] == "quiet" and states[-1]["gain_db"] == 32.0
    assert not states[-1]["call_hold"] and states[-1]["ceiling_db"] is None


def test_set_auto_gain_options_leaves_hackrf_alone():
    from core.rf.hackrf_gain import HackRFAutoGainController, HackRFGains
    tb, _modes, _written = gain_flowgraph()
    tb._gain_controller = HackRFAutoGainController(HackRFGains())
    tb.set_auto_gain_options(True, 20.0)           # no error, nothing to set
    assert not hasattr(tb._gain_controller, "call_hold")


def call_channel_flowgraph():
    tb, _modes, _written = gain_flowgraph()
    tb.num_channels = 5
    tb.rf_freq, tb.freq_offset = 351_212_500.0, 0.0      # channels 351.2000 .. 351.2250 MHz
    tb.config = SimpleNamespace(channelizer=SimpleNamespace(channel_spacing=6250.0),
                                sdr=SimpleNamespace(center_freq=351_212_500.0, freq_offset=0.0))
    return tb


def test_counted_call_channels_follow_the_listening_roles():
    tb = call_channel_flowgraph()
    assert tb._counted_call_channels() is None                       # nothing set: every channel
    tb.set_call_channels([351_200_000, 351_218_750], only=False)      # 除外 / 聞かない
    assert tb._counted_call_channels() == {1, 2, 4}
    tb.set_call_channels([351_206_250], only=True)                    # ソロ
    assert tb._counted_call_channels() == {1}
    tb.set_call_channels([], only=True)                               # ソロ, but muted too
    assert tb._counted_call_channels() == set()
    tb.rf_freq = 351_218_750.0                                        # a band switch moves the raster
    tb.set_call_channels([351_206_250], only=True)
    assert tb._counted_call_channels() == {0}


def test_gain_above_the_tuner_range_offsets_the_squelch_by_the_device_gain():
    """GUI allows 100 dB; an RTL-SDR stops at 49.6 dB. The squelch must move with 49.6, not 100
    (it rose to the 0 dB cap and closed every channel)."""
    tb = backend.test3.__new__(backend.test3)
    tb._hw_agc = False
    tb._gain_controller = AutoGainController(30.0, 0.0, 100.0)
    tb._current_gain = tb._reference_gain = 30.0
    tb._base_squelch = -100.0
    tb.simple_squelch = []
    written = []
    tb._source = SimpleNamespace(is_hackrf=False, has_agc=True, set_gain=lambda channel, gain: written.append(gain),
                                 read_gain=lambda: min(written[-1], 49.6))
    tb._set_gain(100.0)
    assert written == [100.0]
    assert tb._current_gain == pytest.approx(49.6)
    assert tb.squelch_threshold == pytest.approx(-100.0+49.6-30.0)
    assert tb._gain_controller.gain_db == pytest.approx(49.6)
    tb._set_gain(40.0)                                    # inside the range: unchanged behaviour
    assert tb._current_gain == pytest.approx(40.0) and tb.squelch_threshold == pytest.approx(-90.0)
