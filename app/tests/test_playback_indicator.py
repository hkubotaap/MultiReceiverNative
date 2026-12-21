# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from collections import deque

import numpy as np
import pytest

import std_t98_multi_audio_service as service
from core.pipeline.multi_stack_dashboard import ChannelView
from core.pipeline.stack_supervisor import _apply_status_payload
from ipc.message_schema import STATUS_SOURCE_AUDIO


def _prepare_one(output, item, monkeypatch):
    tasks = iter([item])
    def next_chunk():
        task = next(tasks, None)
        if task is None:
            output.closed = True
        return task
    monkeypatch.setattr(output, "_next_chunk", next_chunk)
    output._render()
    assert output.render_error is None
    output.closed = False


@pytest.mark.parametrize("sample,gain,failure,lit", [
    (100, 1, False, True), (100, 0, False, False),
    (0, 1, False, False), (100, 1, True, False),
])
def test_speaker_requires_non_silent_successful_device_write(monkeypatch, sample, gain, failure, lit):
    output = service.AudioOutputWorker(None, None, True, gain)
    pcm = np.full(640, sample, np.int16).tobytes()
    output.enqueue(9, pcm)
    item = output._pop_mixed_chunk_locked()
    _prepare_one(output, item, monkeypatch)
    monkeypatch.setattr(service.time, "sleep", lambda _: None)

    class Stream:
        def write(self, pcm):
            if failure:
                raise service.sd.PortAudioError("test failure")
            return False

        def close(self):
            pass

    output.audio_stream = Stream()
    output._run()
    assert (9 in output.snapshot_playing()) is lit


def test_quality_and_output_status_reach_channel_model(monkeypatch):
    decoder = type("Decoder", (), {"crc_window": deque([True] * 8 + [False] * 2),
                                    "last_reason": "Playing"})()
    payload = {"event": "channel_state", "playback_active": True,
               **service._decoder_quality_payload(decoder)}
    channels = {5: ChannelView(5)}
    monkeypatch.setattr("core.pipeline.stack_supervisor.time.monotonic", lambda: 123.0)
    assert _apply_status_payload(channels, STATUS_SOURCE_AUDIO, 5, payload)
    assert channels[5].crc_percent == 80
    assert channels[5].playback_active and channels[5].playback_updated_at == 123.0
    payload["playback_active"] = False
    _apply_status_payload(channels, STATUS_SOURCE_AUDIO, 5, payload)
    assert not channels[5].playback_active


def _mix_one(output, chunks):
    for channel, sample in chunks:
        output.enqueue(channel, np.full(640, sample, np.int16).tobytes())
    pcm_chunks, _ = output._pop_mixed_chunk_locked()
    channels = [channel for channel, _ in pcm_chunks]
    weights = output._channel_weights(channels, set(output.chunk_channels))
    mixed = service._mix_pcm_chunks([c for _, c in pcm_chunks], 1.0, [weights.get(ch, 1.0) for ch in channels])
    return np.frombuffer(mixed, np.int16)[0], weights


def test_solo_silences_other_channels_without_lowering_soloed_level():
    output = service.AudioOutputWorker(None, None, True, 1)
    output.solo_ids = frozenset({3})
    sample, weights = _mix_one(output, [(3, 1000), (4, 1000), (5, 1000)])
    assert weights == {4: 0.0, 5: 0.0}
    assert sample == 1000  # headroom only counts audible channels


def test_priority_ducks_others_while_talking_and_holds_briefly(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    output = service.AudioOutputWorker(None, None, True, 1)
    output.priority_ids = frozenset({7})
    output.duck_gain = 0.25
    _, weights = _mix_one(output, [(7, 1000), (8, 1000)])
    assert weights == {8: 0.25}
    clock[0] += 1.0  # priority quiet, still inside the hold time
    _, weights = _mix_one(output, [(8, 1000)])
    assert weights == {8: 0.25}
    clock[0] += 1.0
    sample, weights = _mix_one(output, [(8, 1000)])
    assert weights == {} and sample == 1000


def test_silent_priority_channel_does_not_duck(monkeypatch):
    output = service.AudioOutputWorker(None, None, True, 1)
    output.priority_ids = frozenset({7})
    _, weights = _mix_one(output, [(7, 0), (8, 1000)])
    assert weights == {}


def test_roles_resolve_to_channel_ids():
    from core.audio.recordings import channel_ids_for
    options = {"frequencies": {"1": 351_200_000, "2": 351_206_250}, "solo_frequencies": frozenset({351_206_250})}
    assert channel_ids_for(options, "solo_frequencies") == {2}
    assert channel_ids_for(options, "priority_frequencies") == frozenset()


def test_muted_channel_is_not_played_but_others_keep_full_level():
    output = service.AudioOutputWorker(None, None, True, 1)
    output.mute_ids = frozenset({4})
    sample, weights = _mix_one(output, [(3, 1000), (4, 1000)])
    assert weights == {4: 0.0} and sample == 1000


def test_muted_channel_does_not_light_speaker(monkeypatch):
    output = service.AudioOutputWorker(None, None, True, 1)
    output.mute_ids = frozenset({9})
    output.enqueue(9, np.full(640, 100, np.int16).tobytes())
    output.enqueue(8, np.full(640, 100, np.int16).tobytes())
    item = output._pop_mixed_chunk_locked()
    _prepare_one(output, item, monkeypatch)

    class Stream:
        def write(self, pcm):
            return False

        def close(self):
            pass

    output.audio_stream = Stream()
    output._run()
    assert output.snapshot_playing() == {8}
