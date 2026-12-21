# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.rf.freq_error import ESTIMATE_SAMPLES, FrequencyErrorTracker, channel_offsets

RATE, SPACING = 800000.0, 6250


def fsk_channels(offsets, channel_freqs, seed=0, snr_db=15.0):
    """Wideband IQ with one 4FSK STD-T98-like signal per channel, each off by ``offsets`` Hz."""
    rng = np.random.default_rng(seed)
    n = ESTIMATE_SAMPLES
    sps = RATE / 2400
    iq = np.zeros(n, dtype=np.complex128)
    for offset, frequency in zip(offsets, channel_freqs):
        # Equal counts of each level: a random draw's mean alone moves the
        # estimate by ~25 Hz (1 sigma) per 0.33 s, which the tracker's median
        # averages out over many estimates.
        count = int(n / sps) + 4
        symbols = rng.permutation(np.repeat([-3, -1, 1, 3], count // 4))
        deviation = 315.0 * symbols[(np.arange(n) / sps).astype(int)]
        phase = 2 * np.pi * np.cumsum(frequency + offset + deviation) / RATE
        iq += np.exp(1j * phase)
    noise = (rng.normal(size=n) + 1j * rng.normal(size=n)) * np.sqrt(RATE / SPACING / 2) * 10 ** (-snr_db / 20)
    return (iq + noise).astype(np.complex64)


def test_channel_offsets_measure_each_channel():
    freqs = [(39 - 48) * SPACING, (43 - 48) * SPACING, (79 - 48) * SPACING]
    offsets = [1480.0, 1510.0, 1750.0]
    measured = channel_offsets(fsk_channels(offsets, freqs), RATE, freqs, SPACING)
    assert np.allclose(measured, offsets, atol=30), measured


def test_tracker_reports_the_median_across_channels_and_the_suggestion():
    tracker = FrequencyErrorTracker(max_age=60)
    assert tracker.summary(now=0.0) is None
    for at, value in enumerate([1490, 1495, 1485]):
        tracker.add(39, value, at)
    for _ in range(3):
        tracker.add(43, 1510, 1.0)
        tracker.add(79, 1750, 1.0)                 # one station far off on its own
    tracker.add(44, -551, 1.0)                     # a single stray reading is not counted
    summary = tracker.summary(now=2.0, applied_hz=0)
    assert summary["estimate_hz"] == 1510 and summary["channels"] == 3 and summary["samples"] == 9
    assert summary["per_channel"] == {"40": 1490.0, "44": 1510.0, "80": 1750.0}
    assert tracker.summary(now=2.0, applied_hz=1460)["suggested_hz"] == 1460 + 1510
    assert tracker.summary(now=1000.0) is None    # stale estimates expire


def test_retune_failure_retries_independently_of_success_interval(monkeypatch):
    from core.rf.freq_error import AUTO_MIN_INTERVAL_SECONDS, AUTO_RETRY_INTERVAL_SECONDS, make_monitor

    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    attempts = []
    correlator = SimpleNamespace(sync_detect_count=[0] * 3)

    def retune(target):
        attempts.append(target)
        assert monitor.corrector.applied_hz == 100
        assert monitor.corrector.corrections == 0
        clock[0] += 1
        if len(attempts) == 1:
            raise OSError("SDR busy")

    monitor = make_monitor(RATE, SPACING, 3, correlator, None, 100, retune)
    for channel in range(3):
        for _ in range(3):
            monitor.tracker.add(channel, 60, clock[0])
    summary = monitor.tracker.summary(clock[0], 100)
    started = clock[0]
    clock[0] += AUTO_MIN_INTERVAL_SECONDS
    monitor._maybe_retune(summary, clock[0])
    assert monitor.corrector.last_change_at == started
    assert monitor.tracker.summary(clock[0], 100) == summary
    clock[0] += AUTO_RETRY_INTERVAL_SECONDS - 1
    monitor._maybe_retune(summary, clock[0])
    assert attempts == [160]
    clock[0] += 1
    monitor._maybe_retune(summary, clock[0])
    assert attempts == [160, 160]
    assert monitor.corrector.applied_hz == 160
    assert monitor.corrector.corrections == 1
    assert monitor.corrector.last_change_at == clock[0]
    assert monitor.tracker.summary(clock[0], 160)["estimate_hz"] == 0
    next_summary = dict(summary, suggested_hz=220)
    assert monitor.corrector.decide(next_summary, 0, clock[0] + AUTO_MIN_INTERVAL_SECONDS - 1) is None
    assert monitor.corrector.decide(next_summary, 0, clock[0] + AUTO_MIN_INTERVAL_SECONDS) == 220


def test_aggregator_keeps_valid_freq_error_status():
    from core.pipeline.stack_supervisor import StatusAggregator
    from ipc.message_schema import STATUS_SOURCE_RF, StatusPacket

    def packet(state):
        return StatusPacket.from_dict(sequence=0, monotonic_ns=0, source=STATUS_SOURCE_RF, channel_id=0,
                                      payload_dict={"freq_error": state})

    aggregator = StatusAggregator()
    state = {"estimate_hz": 12.5, "applied_hz": 1460.0, "suggested_hz": 1472, "channels": 3, "samples": 40, "spread_hz": 80.0}
    assert aggregator.apply_packet(packet(state)) and aggregator.freq_error == state
    assert not aggregator.apply_packet(packet(dict(state, estimate_hz="x")))
    assert aggregator.freq_error == state


def test_monitor_measures_only_channels_with_ongoing_syncs():
    pytest.importorskip("gnuradio")
    from core.rf.freq_error import make_monitor

    class Publisher:
        def __init__(self): self.sent = []
        def publish(self, channel_id=0, payload_dict=None): self.sent.append(payload_dict); return True
        def close(self): pass

    freqs = [(38 - 48) * SPACING, (42 - 48) * SPACING]   # channel indexes 38, 42 = slots 39, 43
    correlator = SimpleNamespace(sync_detect_count=[0] * 97, last_detect_at=[0.0] * 97)
    monitor = make_monitor(RATE, SPACING, 97, correlator, Publisher(), applied_hz=0.0)
    monitor._store(fsk_channels([1480.0, 1510.0], freqs))
    now = time.monotonic()
    correlator.sync_detect_count[38] = 13            # ongoing call on slot 39
    correlator.last_detect_at[38] = now
    correlator.sync_detect_count[42] = 2             # only stray detections on slot 43
    correlator.last_detect_at[42] = now
    monitor.checked_at = now - 1.0
    monitor._check(now)
    summary = FrequencyErrorTracker(min_samples=1)
    summary._estimates = monitor.tracker._estimates
    summary = summary.summary(now)
    assert summary["channels"] == 1 and list(summary["per_channel"]) == ["39"]
    assert abs(summary["estimate_hz"] - 1480) < 30
