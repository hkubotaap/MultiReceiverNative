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
from core.audio.secret_replay import SecretReplayCall
from test_secret_replay import Decoder, packet


def wait_for(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(.005)
    assert predicate()


def setup_output(monkeypatch, *, delay=.002):
    written = []

    class Stream:
        def write(self, pcm):
            assert threading.current_thread().name == 'std-t98-audio-output'
            written.append(np.frombuffer(pcm, '<i2').copy())
            time.sleep(delay)
            return False

        def close(self): pass

    monkeypatch.setattr(service, '_open_audio_stream', lambda *_: Stream())
    output = service.AudioOutputWorker(None, None, True, 1)
    output.prefill_frames = 1
    return output, written


def test_decode_and_ai_stay_off_device_thread_and_queue_is_bounded(monkeypatch):
    output, written = setup_output(monkeypatch)
    threads = []

    class CheckedDecoder(Decoder):
        def decode(self, *args):
            threads.append(threading.current_thread().name)
            return super().decode(*args)

    def denoise(pcm):
        threads.append(threading.current_thread().name)
        return pcm

    output._denoise = denoise
    call = SecretReplayCall(2, 7, CheckedDecoder)
    call.secret = True
    call.set_key(123)
    for index in range(1, 21): call.append(packet(index), {})
    call.finish()
    output.enqueue_secret(call)
    output.start()
    try:
        wait_for(lambda: len(written) == 20)
        assert [int(pcm[0]) for pcm in written] == list(range(1, 21))
        assert set(threads) == {'std-t98-audio-render'}
        assert output.snapshot_metrics()['max_prepared_frames'] <= service.AUDIO_PREPARED_FRAMES
    finally:
        output.close()
    assert not output.thread.is_alive() and not output.render_thread.is_alive()


def test_writer_continues_prepared_pcm_while_next_ai_render_is_stalled(monkeypatch):
    output, written = setup_output(monkeypatch, delay=.03)
    stalled = threading.Event()
    release = threading.Event()
    renders = []

    def denoise(pcm):
        renders.append(pcm)
        if len(renders) == 4:
            stalled.set()
            release.wait(3)
        return pcm

    output._denoise = denoise
    for index in range(1, 7):
        output.enqueue(2, np.full(3840, index, np.int16).tobytes())
    output.start()
    try:
        assert stalled.wait(2)
        wait_for(lambda: len(written) == 3)
        assert not release.is_set()
        release.set()
        wait_for(lambda: len(written) == 6)
    finally:
        release.set()
        output.close()


def test_sequential_pcm_keeps_overlapping_calls_from_their_heads(monkeypatch):
    output, written = setup_output(monkeypatch)
    output.playback_mode = 'sequential'
    for index in range(1, 4):
        output.enqueue(1, np.full(3840, index, np.int16).tobytes())
        output.enqueue(2, np.full(3840, 10 + index, np.int16).tobytes())
    for call in output._pcm_calls.values(): call.finish()
    output.start()
    try:
        wait_for(lambda: len(written) == 6)
        assert [int(pcm[0]) for pcm in written] == [1, 2, 3, 11, 12, 13]
        assert output.queue_trim_events == 0
    finally:
        output.close()


def test_sequential_secret_calls_keep_order_across_channels(monkeypatch):
    output, written = setup_output(monkeypatch)
    output.playback_mode = 'sequential'
    for channel in (1, 2):
        call = SecretReplayCall(channel, 1, Decoder)
        call.secret = True
        call.set_key(123)
        for index in range(channel * 10, channel * 10 + 3):
            call.append(packet(index, channel), {})
        call.finish()
        output.enqueue_secret(call)
    output.start()
    try:
        wait_for(lambda: len(written) == 6)
        assert [int(pcm[0]) for pcm in written] == [10, 11, 12, 20, 21, 22]
    finally:
        output.close()


def test_simultaneous_limit_still_controls_the_mixed_audio(monkeypatch):
    output, written = setup_output(monkeypatch)
    output.max_playback = 2
    for channel, value in ((1, 1000), (2, 2000), (3, 3000)):
        output.enqueue(channel, np.full(3840, value, np.int16).tobytes())
    output.start()
    try:
        wait_for(lambda: len(written) == 1)
        expected = service._mix_pcm_chunks([np.full(3840, value, np.int16).tobytes()
                                           for value in (1000, 2000, 3000)], 1, [1, 1, 0])
        np.testing.assert_array_equal(written[0], np.frombuffer(expected, np.int16))
        assert set(output.playback_admitted) == {1, 2}
        assert set(output.playback_refused) == {3}
    finally:
        output.close()


def test_sequential_storage_limit_reports_failure_without_growing(monkeypatch):
    output, _ = setup_output(monkeypatch)
    output.playback_mode = 'sequential'
    output.sequential_max_bytes = 7680
    assert output.enqueue(1, bytes(7680)) is not None
    assert output.enqueue(2, bytes(7680)) is None
    assert output.snapshot_metrics()['sequential_error']
    assert sum(call.pending_bytes for call in output._pcm_calls.values()) == 7680
    output.close()


def test_changing_to_sequential_keeps_queued_audio_and_mute_allows_next_call(monkeypatch):
    output, written = setup_output(monkeypatch)
    for channel in (1, 2):
        for value in (channel * 10, channel * 10 + 1):
            output.enqueue(channel, np.full(3840, value, np.int16).tobytes())
    output.set_playback_mode('sequential')
    assert not output.pending_channels
    output.mute_ids = {1}
    for call in output._pcm_calls.values(): call.finish()
    output.start()
    try:
        wait_for(lambda: len(written) == 2)
        assert [int(pcm[0]) for pcm in written] == [20, 21]
        output.mute_ids = set()
        wait_for(lambda: len(written) == 4)
        assert [int(pcm[0]) for pcm in written] == [20, 21, 10, 11]
    finally:
        output.close()


def test_changing_to_simultaneous_keeps_history_before_new_live_audio(monkeypatch):
    output, written = setup_output(monkeypatch)
    output.set_playback_mode('sequential')
    output.enqueue(1, np.full(3840, 10, np.int16).tobytes())
    output.set_playback_mode('simultaneous')
    output.enqueue(1, np.full(3840, 11, np.int16).tobytes())
    output._pcm_calls[1].finish()
    output.start()
    try:
        wait_for(lambda: len(written) == 2)
        assert [int(pcm[0]) for pcm in written] == [10, 11]
    finally:
        output.close()


def test_slow_decoder_cleanup_does_not_lock_out_the_device_writer(monkeypatch):
    output, written = setup_output(monkeypatch, delay=.03)
    closing = threading.Event()
    release = threading.Event()

    class SlowCloseDecoder(Decoder):
        def close(self):
            closing.set()
            release.wait(3)

    call = SecretReplayCall(2, 1, SlowCloseDecoder)
    call.secret = True
    call.set_key(123)
    for index in range(1, 7): call.append(packet(index), {})
    call.finish()
    output.enqueue_secret(call)
    output.start()
    try:
        assert closing.wait(2)
        wait_for(lambda: len(written) == 6)
        assert not release.is_set()
    finally:
        release.set()
        output.close()


def test_prepared_pcm_counts_toward_jitter_buffer_and_pending_metrics(monkeypatch):
    output, _ = setup_output(monkeypatch)
    output.prefill_frames = 4
    output.prepared.extend([(bytes(7680), {2})] * 2)
    output._writing_channels = {2}
    assert output.fill_room(2) == 0
    assert output.snapshot_metrics()['pending_bytes'] == 15360
    arrivals = []
    output.health.arrival = lambda *args: arrivals.append(args)
    output.note_arrival(2, 0)
    assert arrivals[0][2] is True
    output.close()
