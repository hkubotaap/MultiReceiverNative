# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import threading
import time

import numpy as np

import std_t98_multi_audio_service as service

BURST = np.full(3840, 1000, np.int16).tobytes()  # 80 ms at 48 kHz


def make_output(monkeypatch, clock):
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    return service.AudioOutputWorker(None, None, True, 1)


def popped(output):
    pcm_chunks, _ = output._pop_mixed_chunk_locked(output._ready_channels_locked(service.time.monotonic()))
    return [channel for channel, _ in pcm_chunks]


def test_live_channel_waits_for_four_bursts(monkeypatch):
    clock = [10.0]
    output = make_output(monkeypatch, clock)
    for _ in range(service.AUDIO_LIVE_PREFILL_FRAMES - 1):
        output.enqueue(3, BURST)
        clock[0] += .08
        assert popped(output) == []
    output.enqueue(3, BURST)
    assert popped(output) == [3]
    # Once started it keeps playing down to empty without waiting again.
    assert [popped(output) for _ in range(3)] == [[3], [3], [3]]
    assert popped(output) == []


def test_joining_channel_has_its_own_prefill(monkeypatch):
    clock = [10.0]
    output = make_output(monkeypatch, clock)
    for _ in range(6):
        output.enqueue(3, BURST)
    output.enqueue(4, BURST)
    assert popped(output) == [3]  # channel 4 has one burst: not yet
    for _ in range(3):
        output.enqueue(4, BURST)
    assert popped(output) == [3, 4]


def test_short_transmission_tail_plays_after_silence(monkeypatch):
    clock = [10.0]
    output = make_output(monkeypatch, clock)
    output.enqueue(5, BURST)
    output.enqueue(5, BURST)
    clock[0] += service.AUDIO_LIVE_FLUSH_SECONDS - .01
    assert popped(output) == []
    clock[0] += .02
    assert popped(output) == [5]
    assert popped(output) == [5]


def test_running_dry_refills_before_resuming(monkeypatch):
    clock = [10.0]
    output = make_output(monkeypatch, clock)
    for _ in range(4):
        output.enqueue(6, BURST)
    for _ in range(4):
        assert popped(output) == [6]
    output.enqueue(6, BURST)  # late burst after an underrun
    assert popped(output) == []
    for _ in range(3):
        output.enqueue(6, BURST)
    assert popped(output) == [6]


def test_configured_prefill_and_queue_limit(monkeypatch):
    clock = [10.0]
    output = make_output(monkeypatch, clock)
    output.prefill_frames = 8
    for _ in range(7):
        output.enqueue(2, BURST)
    assert popped(output) == []
    output.enqueue(2, BURST)
    assert popped(output) == [2]
    # A deep buffer keeps prefill + headroom bursts without trimming.
    output.prefill_frames = 10
    for _ in range(16):
        output.enqueue(3, BURST)
    assert len(output.pending_channels[3].pending_pcm) == 16
    assert output.snapshot_metrics()["queue_trim_events"] == 0
    # One frame plays as soon as it arrives.
    output.prefill_frames = 1
    output.enqueue(4, BURST)
    assert 4 in popped(output)


def test_jittered_arrival_plays_without_gaps():
    """Bursts arrive late by up to 200 ms; output runs at real time."""
    output = service.AudioOutputWorker(None, None, True, 1)
    writes = []

    class Stream:
        def write(self, pcm):
            writes.append(time.monotonic())
            time.sleep(len(pcm) / (service.SAMPLE_RATE * service.AUDIO_BYTES_PER_FRAME))
            return False

        def close(self):
            pass

    output.audio_stream = Stream()
    output.start()
    rng = np.random.default_rng(3)
    started = time.monotonic()
    count = 30
    for index in range(count):
        # Nominal 80 ms cadence, each burst delayed by 0-200 ms (clumped arrival).
        due = started + index * .08 + rng.uniform(0, .2)
        time.sleep(max(0, due - time.monotonic()))
        output.enqueue(1, BURST)
    deadline = time.monotonic() + 3
    while len(writes) < count and time.monotonic() < deadline:
        time.sleep(.02)
    output.close()
    assert len(writes) == count
    gaps = np.diff(writes)
    # Each write lasts 80 ms; a later write start means the speaker went silent.
    assert gaps.max() < .12, gaps.max()
    metrics = output.snapshot_metrics()
    assert metrics["queue_trim_events"] == 0
