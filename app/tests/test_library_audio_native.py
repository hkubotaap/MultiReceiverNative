# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exercise the production C callback without opening an output device."""
import os
from pathlib import Path

import numpy as np
import pytest

from core.audio.library_audio import NativeOutput


@pytest.fixture
def output():
    if os.name != "nt" or not (Path(__file__).parents[1] / "core/audio/native/library_audio.json").is_file():
        pytest.skip("Build the native library audio backend first")
    import sounddevice
    player = NativeOutput(sounddevice)
    try:
        yield player
    finally:
        player.close()


def callback(player, count):
    pcm = np.empty(count, np.int16)
    result = player.dll.library_audio_callback(None, pcm.ctypes.data, count, None, 0, player.handle)
    return result, pcm


def test_progressive_append_keeps_position_during_underrun_and_finishes(output):
    output.load(np.array([100, -100], np.int16), 8000, 8, True)
    status, pcm = callback(output, 4)
    np.testing.assert_array_equal(pcm, [100, -100, 0, 0])
    assert status == 0 and output.status().position == 2
    output.append(np.array([200, 300], np.int16))
    status, pcm = callback(output, 4)
    np.testing.assert_array_equal(pcm, [200, 300, 0, 0])
    assert status == 0 and output.status().position == 4
    output.finish()
    status, pcm = callback(output, 4)
    assert status == 1 and not np.any(pcm)
    assert output.status().finished and output.status().length == 4


def test_gain_and_seek_preserve_original_pcm_and_clip_like_existing_player(output):
    source = np.array([30000, -30000, 1000, -1000], np.int16)
    output.load(source, 8000, 4, False)
    output.volume(2)
    _, pcm = callback(output, 2)
    np.testing.assert_array_equal(pcm, [32767, -32768])
    assert output.status().position == 2
    output.volume(.5)
    assert output.status().position == 2
    _, pcm = callback(output, 2)
    np.testing.assert_array_equal(pcm, [500, -500])
    output.seek(0)
    output.volume(1)
    _, pcm = callback(output, 4)
    np.testing.assert_array_equal(pcm, source)


def test_replaced_stream_rejects_old_native_token(output):
    output.load(np.array([1], np.int16), 8000, 8, True)
    old = output.token
    output.load(np.array([9], np.int16), 8000, 8, True)
    source = np.array([7, 7], np.int16)
    output.check(output.dll.library_audio_append(output.handle, source.ctypes.data, len(source), old))
    assert output.status().filled == 1
    output.check(output.dll.library_audio_finish(output.handle, old))
    assert output.status().streaming
    output.append(source)
    _, pcm = callback(output, 3)
    np.testing.assert_array_equal(pcm, [9, 7, 7])


def test_first_callback_and_first_nonzero_audio_are_distinct(output):
    output.load(np.array([0, 0, 100, -100], np.int16), 8000, 4, False)
    callback(output, 2)
    assert output.status().first_callback and not output.status().first_audio
    callback(output, 2)
    assert output.status().first_audio >= output.status().first_callback


def test_existing_seek_player_routes_progressive_data_to_c_without_ui_changes(output, monkeypatch):
    import key_tool
    monkeypatch.setattr("core.audio.library_audio.NativeOutput", lambda _sd: output)
    monkeypatch.setattr(output, "play", lambda _device, _restart: None)
    player = key_tool.SeekPlayer()
    player.available = True
    try:
        token = player.start_stream(8000, 8)
        player.append(np.array([100, 200], np.int16), token)
        player.play()
        assert player._native is output and player._native_error is None
        _, pcm = callback(output, 4)
        np.testing.assert_array_equal(pcm, [100, 200, 0, 0])
        player.append(np.array([300, 400], np.int16), token)
        player.finish_stream(token)
        _, pcm = callback(output, 4)
        np.testing.assert_array_equal(pcm, [300, 400, 0, 0])
        assert player.duration() == 4 / 8000
        assert player.position_sec() == 4 / 8000
        player.seek_frac(.5)
        _, pcm = callback(output, 2)
        np.testing.assert_array_equal(pcm, [300, 400])
    finally:
        player.close()


def test_native_failure_keeps_existing_output_adapter(monkeypatch):
    import key_tool
    class Stream:
        samplerate = 8000
        def start(self): pass
        def stop(self): pass
        def close(self): pass
    class Broken:
        def __init__(self, _sd): raise OSError("native backend unavailable")
    monkeypatch.setattr("core.audio.library_audio.NativeOutput", Broken)
    player = key_tool.SeekPlayer()
    player.available = True
    stream = Stream()
    monkeypatch.setattr(player._sd, "OutputStream", lambda **_kwargs: stream)
    try:
        player.load(np.array([1, 2, 3], np.int16), 8000)
        player.play()
        assert player.playing and player._stream is stream
        assert player._native_error == "native backend unavailable"
    finally:
        player.close()
