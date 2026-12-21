# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C playback consumes packed bytes; existing diagnostic sequence operations work."""
import gc

import numpy as np
import pytest

import key_tool
from post_decode import (read_raw, read_raw_for_playback, decode_to_pcm, decode_to_pcm_array,
                         IndependentCodec, build_burst_payload)
from core.audio.recording_io import PackedFrames, library
from test_native_recording import recording


@pytest.fixture(autouse=True)
def backend():
    if library() is None:
        pytest.skip("Build native recording I/O first")


def test_lazy_sequence_index_slice_equality_and_burst_payload(tmp_path):
    path,expected,_=recording(tmp_path,0)
    frequency,frames,csm,secret=read_raw_for_playback(path)
    assert isinstance(frames,PackedFrames)
    assert isinstance(read_raw(path)[1],list)
    assert (frequency,frames,csm,secret)==read_raw(path)
    assert frames==expected and list(frames)==expected
    for index in (0,3,-1,-len(frames)):
        assert frames[index]==expected[index]
    for section in (slice(None),slice(2,9),slice(-9,-1),slice(20,4),slice(99,999),slice(None,None,-1),slice(None,None,3)):
        assert frames[section]==expected[section]
    assert isinstance(frames[2:9],PackedFrames) and frames[2:9]._data is frames._data
    assert build_burst_payload(frames)==build_burst_payload(expected)
    for bad in (len(frames),-len(frames)-1):
        with pytest.raises(IndexError):frames[bad]
    with pytest.raises(ValueError):frames[::0]
    with pytest.raises(AttributeError):frames.blocks_per_frame=1
    with pytest.raises(AttributeError):del frames._data
    # A slice remains valid after the parent object and source file are gone.
    sliced=frames[3:7];del frames;gc.collect();path.unlink()
    assert list(sliced)==expected[3:7]
    import ctypes as ct
    owner,pointer,blocks=sliced.native_buffer()
    del sliced;gc.collect()
    assert ct.string_at(pointer,blocks*9)==b"".join(block for frame in expected[3:7] for block in frame)


@pytest.mark.parametrize("key",[0,123,(2<<15)|123])
def test_native_progressive_decode_does_not_materialize_frames(tmp_path,monkeypatch,key):
    path,expected,_=recording(tmp_path,key)
    frames=read_raw_for_playback(path)[1]
    reference=IndependentCodec(native=False)
    wanted=np.asarray(decode_to_pcm(expected,key,reference),np.int16)
    original=PackedFrames.__getitem__
    def access(self,index):
        if not isinstance(index,slice):
            pytest.fail("Playback materialized a frame/block list")
        return original(self,index)
    monkeypatch.setattr(PackedFrames,"__getitem__",access)
    actual=IndependentCodec()
    chunks=[decode_to_pcm_array(frames[:2],key,actual),decode_to_pcm_array(frames[2:17],key,actual),
            decode_to_pcm_array(frames[17:],key,actual)]
    np.testing.assert_array_equal(np.concatenate(chunks),wanted)
    assert all(x.dtype==np.int16 and x.flags.owndata for x in chunks)
    assert actual.native_batches==3 and actual.engine.last_meta==reference.engine.last_meta


def test_diagnostic_metadata_and_pooling_keep_existing_semantics(tmp_path):
    path,expected,_=recording(tmp_path,123)
    frames=read_raw_for_playback(path)[1]
    ma,mb=[],[]
    a,b=IndependentCodec(),IndependentCodec(native=False)
    assert a.decode(frames,123,ma)==b.decode(expected,123,mb) and ma==mb
    pooled=[];pooled+=frames[:2];pooled+=frames[-2:]
    assert pooled==expected[:2]+expected[-2:]
    a,b=IndependentCodec(),IndependentCodec()
    assert isinstance(a.decode(frames[:2],0),list)
    reference=np.asarray(IndependentCodec().decode(expected[:2],0),np.int16)
    np.testing.assert_array_equal(decode_to_pcm_array(frames[:2],0,b),reference)


def test_existing_tool_reader_uses_compact_storage_and_old_distribution_falls_back(tmp_path,monkeypatch):
    from core.audio import recording_io
    path,expected,_=recording(tmp_path,0)
    assert isinstance(key_tool.read_raw(path)[1],PackedFrames)
    monkeypatch.setattr(recording_io,"library",lambda:None)
    assert read_raw_for_playback(path)[1]==expected
    assert isinstance(read_raw_for_playback(path)[1],list)
