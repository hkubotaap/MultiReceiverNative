# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Gap, quality and interpolation kernels preserve their previous state machines."""
import numpy as np
import pytest
from types import SimpleNamespace

from core.audio import listening_dsp, recovery
from core.audio.plc import PitchConcealer
from core.audio.voice_playback import VoicePlayback
from post_decode import IndependentCodec
from test_library_decode_native import same_state
from test_lost_frame_fill import _voice


@pytest.fixture(autouse=True)
def backend():
    if listening_dsp.library() is None:
        pytest.skip("Build native listening DSP first")


@pytest.mark.parametrize("hq",[False,True])
@pytest.mark.parametrize("factor",[1,2,6])
def test_resampling_matches_reference_across_chunks_and_mode_switches(monkeypatch,hq,factor):
    a,b=VoicePlayback(),VoicePlayback();rng=np.random.default_rng(41)
    source=rng.integers(-32768,32768,2417,dtype=np.int16)
    for high in (hq,not hq,hq):
        position=0
        for size in (1,7,31,160,317,640,1261):
            block=source[position:position+size];position+=len(block)
            got=a.upsample(block,factor,high)
            with monkeypatch.context() as patch:
                patch.setattr(listening_dsp,"library",lambda:None)
                expected=b.upsample(block,factor,high)
            np.testing.assert_array_equal(np.frombuffer(got,'<i2'),np.frombuffer(expected,'<i2'))
            assert a.previous_sample==b.previous_sample
            if a.fir_history is not None:np.testing.assert_array_equal(a.fir_history,b.fir_history)
            else:assert b.fir_history is None


def test_pitch_filler_recovery_and_all_state_match_reference():
    rng=np.random.default_rng(17)
    a,b=PitchConcealer(),PitchConcealer(native=False)
    assert not a.ready and np.array_equal(a.conceal(71),b.conceal(71))
    for cycle in range(4):
        for size in (160,37,640):
            source=rng.integers(-7000,7000,size,dtype=np.int16)
            np.testing.assert_array_equal(a.push(source),b.push(source))
        for count in (1,79,160,640,97):
            np.testing.assert_array_equal(a.conceal(count),b.conceal(count))
            assert (a.lost,a.position,a.periods,a.period)==(b.lost,b.position,b.periods,b.period)
        np.testing.assert_array_equal(a.history,b.history)
    a.reset();b.reset();assert not a.ready and a.lost==b.lost==0


def test_reception_threshold_hysteresis_and_partial_ramps_match_reference(monkeypatch):
    a,b=VoicePlayback(),VoicePlayback();rng=np.random.default_rng(44)
    for i,percent in enumerate([None,80.,47.,20.,10.,49.,55.,59.9,60.,100.,None]*3):
        received=i+1
        for decoder in (a,b):decoder.reception=SimpleNamespace(short_percent=percent,counts={"received":received})
        options=dict(playback_quality_min_percent=50)
        a._update_quality_target(options,False)
        with monkeypatch.context() as patch:
            patch.setattr(listening_dsp,"library",lambda:None);b._update_quality_target(options,False)
        assert a.quality_low==b.quality_low and a.quality_target==b.quality_target
        for size in (1,37,239,240,317):
            pcm=rng.integers(-32768,32768,size,dtype=np.int16)
            got=a._apply_quality_gain(pcm)
            with monkeypatch.context() as patch:
                patch.setattr(listening_dsp,"library",lambda:None);expected=b._apply_quality_gain(pcm)
            np.testing.assert_array_equal(got,expected);assert a.quality_gain==b.quality_gain


def test_recovered_gate_restores_expired_tail_and_large_counters(monkeypatch):
    actual,original={},{}
    rng=np.random.default_rng(17)
    now=0.
    for i in range(200):
        now+=float(rng.choice([.08,.08,1.1,2.]))
        packet=_voice(missed=int(rng.integers(0,12)),recovered=bool(i%3))
        options=dict(flywheel_recovery=bool(i%4==0))
        got=recovery.gate_recovered(packet,options,actual,now)
        with monkeypatch.context() as patch:
            patch.setattr(listening_dsp,"library",lambda:None)
            expected=recovery.gate_recovered(packet,options,original,now)
        assert got==expected and actual==original
    packet=_voice(missed=3,recovered=True)
    actual={packet.channel_id:(2**100,now)};original=dict(actual)
    got=recovery.gate_recovered(packet,{"flywheel_recovery":False},actual,now)
    with monkeypatch.context() as patch:
        patch.setattr(listening_dsp,"library",lambda:None)
        expected=recovery.gate_recovered(packet,{"flywheel_recovery":False},original,now)
    assert got==expected and actual==original


@pytest.mark.parametrize("frames",[0,1,4,48])
def test_missing_codec_batch_pcm_and_complete_state_match_original(frames):
    from vendor.ambe2 import bitio
    raw=bitio.c_to_dibit36(bitio.encode_u(bitio.b_to_u((40,3,12,42,5,2,1,2,3))))
    a,b=IndependentCodec(),IndependentCodec()
    a.decode([[raw]*4],0);b.decode([[raw]*4],0)
    actual=a.engine.missing(frames)
    expected=np.concatenate([b.engine._run(missing=True)[0] for _ in range(frames)]) if frames else np.zeros(0,np.int16)
    np.testing.assert_array_equal(actual,expected);same_state(a,b)


@pytest.mark.parametrize("hq",[False,True])
def test_saved_packet_pipeline_with_gaps_recovery_quality_and_plc(tmp_path,monkeypatch,hq):
    from core.audio import library_decode
    from core.audio.offline_render import render
    from test_native_recording import recording
    _,frames,rows=recording(tmp_path,123)
    options=dict(speaker_agc=True,pitch_plc=True,crc_concealment=True,fill_lost_frames=True,
                 soft_voice_fec=True,hq_resampler=hq,flywheel_recovery=False,
                 playback_quality_min_percent=55,listen_preserve_audio=False)
    actual=render(frames,rows,123,options,secret=True)
    with monkeypatch.context() as patch:
        patch.setattr(listening_dsp,"library",lambda:None)
        patch.setattr(library_decode,"library",lambda:None)
        expected=render(frames,rows,123,options,secret=True)
    for a,b in zip(actual,expected):np.testing.assert_array_equal(a,b)
