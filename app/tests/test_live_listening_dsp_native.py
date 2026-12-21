# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The live output worker reuses the verified C chain without changing policy."""
import numpy as np
import pytest
from types import SimpleNamespace

from core.audio import listening_dsp
from core.audio.listening_enhance import ListenEnhancer
import std_t98_multi_audio_service as service


def test_live_worker_controls_pending_audio_and_idle_reset_match_original():
    if listening_dsp.library() is None:
        pytest.skip("Build native listening DSP first")
    worker=service.AudioOutputWorker(None,None,True,1)
    assert worker.enhancer._native_enabled
    reference=ListenEnhancer(service.SAMPLE_RATE,native=False)
    rng=np.random.default_rng(51)
    blocks=[rng.integers(-5000,5000,n,dtype=np.int16).tobytes() for n in (7680,3840,41,9600)]
    settings=[{},dict(listen_noise_percent=70,listen_low_cut_hz=300,listen_high_cut_hz=2200,
                      listen_clarity_db=7,listen_compression=60,listen_gain_db=8)]
    for values in settings:
        worker.listen_values=values
        for block in blocks:
            reference.configure(values)
            assert worker._denoise(block)==reference.process(block)
        if values:
            history=worker.enhancer.noise.history.copy()
            worker.enqueue(3,blocks[0])
            assert worker._denoise_tail()==b""
            np.testing.assert_array_equal(worker.enhancer.noise.history,history)
            worker.pending_channels.clear()
            worker.replay_calls[3]=[SimpleNamespace(ready=True,has_output=False)]
            assert worker._denoise_tail()==b""
            np.testing.assert_array_equal(worker.enhancer.noise.history,history)
            worker.replay_calls.clear()
        assert worker._denoise_tail()==b""
        reference.reset()
        assert worker._denoise(blocks[0])==reference.process(blocks[0])


@pytest.mark.parametrize("gain", [1.,3.7])
@pytest.mark.parametrize("hold", [None,[False,True,False,True],[True]*20])
@pytest.mark.parametrize("params", [None,dict(target=.2,max_gain=4.,floor=.001,release=1.6)])
def test_live_speech_agc_preserves_pcm_hold_and_gain_carry(gain,hold,params):
    from core.audio.voice_playback import SpeechAgc
    if listening_dsp.library() is None:
        pytest.skip("Build native listening DSP first")
    actual,original=SpeechAgc(gain),SpeechAgc(gain,native=False)
    rng=np.random.default_rng(51)
    for segment in range(2):
        actual.new_segment();original.new_segment()
        for count,level in ((1280,1200),(417,200),(8000,12000),(960,0)):
            source=rng.integers(-level,level+1,count,dtype=np.int16)
            np.testing.assert_array_equal(actual.process(source,hold,params),original.process(source,hold,params))
            assert actual.gain==original.gain and actual.env==original.env and actual.fast_left==original.fast_left
