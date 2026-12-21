# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Batch-only codec transport, continuity boundaries and exact frame replay."""
from types import SimpleNamespace
import numpy as np
import pytest
from core.audio.batch_vocoder import BatchVocoder


@pytest.fixture
def backend(monkeypatch):
    state=SimpleNamespace(calls=[],resets=0,closed=False,shared_closed=False,bad=False)
    def reset():state.resets+=1
    def close():state.closed=True
    def shared():state.shared_closed=True
    def decode_many(frames):
        state.calls.append(list(frames))
        return [(np.full(159 if state.bad else 160,f.info[0],np.int16),'VOICE') for f in frames]
    decoder=SimpleNamespace(worker=SimpleNamespace(reset=reset),decode_many=decode_many,
        close=close,module=SimpleNamespace(close_shared=shared))
    monkeypatch.setattr('core.analysis.codec_comparison.create_decoder',lambda name:decoder)
    return state


def test_missing_time_and_untrusted_frames_are_not_sent_as_clean_speech(backend):
    adapter=BatchVocoder('ambe2-neurodec')
    a,b,bad=bytes([1])*7,bytes([2])*7,bytes([3])*7
    adapter._decode(a);adapter.missing(4);adapter._decode(b);adapter._decode(bad,(4,0,True))
    adapter.synthesize()
    assert [len(x) for x in backend.calls]==[1,1] and backend.resets==1
    assert backend.closed and backend.shared_closed
    np.testing.assert_array_equal(adapter._decode(a)[0],np.ones(160,np.int16))
    assert len(adapter.missing(4))==640
    np.testing.assert_array_equal(adapter._decode(b)[0],np.full(160,2,np.int16))
    pcm,action=adapter._decode(bad,(4,0,True))
    assert action=='MUTED' and not pcm.any() and adapter.position==3


def test_v2_request_limit_preserves_causal_state(backend):
    adapter=BatchVocoder('neural-gpu-v2')
    for _ in range(4100):adapter._decode(bytes(7))
    adapter.synthesize()
    assert [len(x) for x in backend.calls]==[4096,4] and backend.resets==0


def test_neurodec_keeps_a_segment_whole_for_lookahead(backend):
    adapter=BatchVocoder('ambe2-neurodec')
    for _ in range(4100):adapter._decode(bytes(7))
    adapter.synthesize()
    assert [len(x) for x in backend.calls]==[4100]


def test_replay_mismatch_is_an_error(backend):
    adapter=BatchVocoder('neural-gpu-v2');adapter._decode(bytes(7));adapter.synthesize()
    with pytest.raises(RuntimeError,match='一致しません'):adapter._decode(bytes([1])*7)


def test_invalid_audio_is_reported_and_worker_closed(backend):
    backend.bad=True
    adapter=BatchVocoder('neural-gpu-v2');adapter._decode(bytes(7))
    with pytest.raises(ValueError,match='不正な音声'):adapter.synthesize()
    assert backend.closed and backend.shared_closed
