# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""CRC and fixed volume compare with the untouched Python reference branches."""
import ctypes as ct

import numpy as np
import pytest

import key_tool
from core.audio import library_postprocess as native


@pytest.fixture
def backend():
    function = native.library
    if function() is None:
        pytest.skip("Build native recording postprocess first")
    return function


@pytest.mark.parametrize("mode", ["raw", "mute", "skip", "repeat"])
@pytest.mark.parametrize("kind", ["mixed", "all_bad", "all_good", "unknown", "empty", "unaligned"])
def test_crc_pcm_length_counts_and_source_match_reference(backend, monkeypatch, mode, kind):
    rng = np.random.default_rng(91)
    frames = 0 if kind == "empty" else 41
    pcm = rng.integers(-32768, 32768, frames*640, dtype=np.int16)
    quality = []
    for i in range(frames):
        ok = True if kind == "all_good" else False if kind == "all_bad" else i % 11 in (3, 4, 10)
        quality.append(None if kind == "mixed" and i % 9 == 0 else (ok, [True, i % 2 == 0, i % 4 == 0, False]))
    if kind == "unknown":
        quality = None
    elif kind == "unaligned":
        quality = quality[:-1]
    before = pcm.copy()
    got = key_tool.conceal_pcm(pcm, quality, mode)
    monkeypatch.setattr(native, "library", lambda: None)
    expected = key_tool.conceal_pcm(pcm, quality, mode)
    np.testing.assert_array_equal(got[0], expected[0])
    assert got[1] == expected[1]
    if kind == "all_bad" and mode == "skip":
        assert len(got[0]) == 0 and got[1][0] == frames
    np.testing.assert_array_equal(pcm, before)


@pytest.mark.parametrize("length", [0, 1, 159, 160, 161, 30000])
@pytest.mark.parametrize("floating", [False, True])
def test_whole_fixed_gain_and_scaling_match_reference(backend, monkeypatch, length, floating):
    rng = np.random.default_rng(12)
    pcm = rng.normal(0, 4600, length)
    if not floating:
        pcm = pcm.astype(np.int16)
    before = pcm.copy()
    got_gain = key_tool.normalize_gain(pcm)
    got = key_tool.normalize_speech(pcm)
    monkeypatch.setattr(native, "library", lambda: None)
    assert got_gain == key_tool.normalize_gain(pcm)
    np.testing.assert_array_equal(got, key_tool.normalize_speech(pcm))
    np.testing.assert_array_equal(pcm, before)


@pytest.mark.parametrize("rate", [8000, 48000])
@pytest.mark.parametrize("volume", [0., .37, 1., 2.])
def test_fixed_stream_irregular_chunks_volume_and_final_gain(backend, monkeypatch, rate, volume):
    rng = np.random.default_rng(38)
    pcm = (rng.standard_normal(rate*3+39) * np.resize(np.repeat([0, 10, 1000, 12000], 591), rate*3+39)).clip(-32768,32767).astype(np.int16)
    actual = key_tool._ListeningVolume(rate, True, False, volume)
    monkeypatch.setattr(native, "library", lambda: None)
    original = key_tool._ListeningVolume(rate, True, False, volume)
    position = 0
    while position < len(pcm):
        length = int(rng.integers(1, rate//3))
        chunk = pcm[position:position+length]
        position += len(chunk)
        np.testing.assert_array_equal(actual.process(chunk), original.process(chunk))
        assert actual.gain == original.gain
    assert actual.gain == key_tool.normalize_gain(pcm)
    actual._native_fixed.close()


def test_crc_abi_rejects_short_output_without_modification(backend):
    dll = backend()
    source = np.arange(640, dtype=np.int16)
    quality = np.array([1,15], np.uint8)
    scratch, output = np.zeros(640), np.full(640, 77, np.int16)
    counts = native.Counts()
    result = dll.library_postprocess_crc(source.ctypes.data, 1, quality.ctypes.data, 1,
        scratch.ctypes.data, output.ctypes.data, 639, ct.byref(counts))
    assert result == -1 and np.all(output == 77)


@pytest.mark.parametrize("mode", ["raw", "mute", "skip", "repeat"])
def test_existing_progressive_playback_and_replay_match_original(backend, monkeypatch, mode):
    from test_listening_agc import fake_tool, immediate_threads
    immediate_threads(monkeypatch)
    pcm = np.random.default_rng(7).integers(-14000,14000,40*640,dtype=np.int16)
    quality = [(i % 5 != 2, [True,True,i % 3 != 1,True]) for i in range(40)]
    monkeypatch.setattr(key_tool,"edu_frame_quality",lambda *args:quality)
    monkeypatch.setattr(key_tool,"decode_to_pcm",lambda frames,*args:np.concatenate(frames))
    results=[]
    for enabled in (False,True):
        monkeypatch.setattr(native,"library",backend if enabled else lambda:None)
        tool=fake_tool();tool.frames=list(pcm.reshape(-1,640));tool.curpath="chosen.t98raw"
        tool.followvar.value=False;tool._crc_mode=lambda:mode
        tool._play_key_progressive(0,1,start_frac=.25)
        tool._replay();replayed=tool._play.loaded.copy();tool._replay()
        np.testing.assert_array_equal(tool._play.loaded,replayed)
        results.append((tool._play.stream,tool._cur_raw_pcm,tool._cur_pcm,replayed))
    for got,expected in zip(results[1],results[0]):
        np.testing.assert_array_equal(got,expected)
