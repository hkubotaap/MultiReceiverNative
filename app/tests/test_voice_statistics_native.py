# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from collections import deque
from types import SimpleNamespace
from itertools import product
from unittest.mock import patch
import math
import numpy as np
from core.audio import listening_dsp as dsp


def reference_statistics(pcm):
    values = pcm.astype(np.float64)
    return math.sqrt(float(np.mean(values*values))), np.count_nonzero(np.diff(np.signbit(values)))/160


def reference_quality(c, listening):
    previous = c.key_mismatch
    if c.secret is False:
        return False
    if not listening and len(c.voice_quality) >= 30:
        maximum = max(rms for rms, _ in c.voice_quality)
        active = [zcr for rms, zcr in c.voice_quality if rms > maximum*.20]
        if len(active) >= 30:
            return sum(zcr < .18 for zcr in active)/len(active) < .15
    return previous


def test_statistics_exact_int16_and_strides():
    assert hasattr(dsp.library(), 'listening_dsp_voice_statistics')
    rng = np.random.default_rng(1203)
    inputs = [np.zeros(160, np.int16), np.full(160, -32768, np.int16),
              np.full(160, 32767, np.int16), np.resize(np.array([-32768, 32767, 0], np.int16),160)]
    inputs += [rng.integers(-32768,32768,320,dtype=np.int16)[::2] for _ in range(1000)]
    for pcm in inputs:
        assert dsp.voice_statistics(pcm) == reference_statistics(pcm)
    assert dsp.voice_statistics(np.zeros(160, np.float64)) is None
    assert dsp.voice_statistics(np.zeros(159, np.int16)) is None


def test_quality_thresholds_and_history_exact():
    rms_values = [0., 20., np.nextafter(20., 0.), np.nextafter(20., 100.), 100.]
    zcr_values = [.18, np.nextafter(.18, 0.), np.nextafter(.18, 1.)]
    for count, speech, rms, zcr in product((0, 29, 30, 31, 80), (0, 4, 5, 12), rms_values, zcr_values):
        rows = [(rms, .5)]*count
        for i in range(min(speech, count)):
            rows[i] = (rms, zcr)
        if rows:
            rows[-1] = (100., .5)
        for secret, listening, previous in product((None, False, True), (False, True), (False, True)):
            c = SimpleNamespace(voice_quality=deque(rows,maxlen=80),secret=secret,key_mismatch=previous)
            expected = reference_quality(c,listening)
            assert dsp.key_quality(c,listening)
            assert c.key_mismatch == expected
            assert list(c.voice_quality) == rows
    # Exact .15 fraction, plus both sides and NaN ordering in max().
    for speech in (2,3,4,5,6):
        for special in (None, (float('nan'), .1), (100., float('nan')), (float('inf'), 0.)):
            rows = [(100., .1)]*speech+[(100., .5)]*(40-speech)
            if special is not None: rows[0] = special
            c = SimpleNamespace(voice_quality=rows,secret=True,key_mismatch=True)
            expected = reference_quality(c,False)
            assert dsp.key_quality(c,False) and c.key_mismatch == expected


def test_older_library_fallback():
    c = SimpleNamespace(voice_quality=[],secret=False,key_mismatch=True)
    with patch.object(dsp,'library',return_value=None):
        assert dsp.voice_statistics(np.zeros(160,np.int16)) is None
        assert not dsp.key_quality(c,False)
        assert c.key_mismatch is True


def test_key_rejection_and_recovery_stream():
    from core.audio.voice_playback import VoicePlayback
    from core.audio.ambe_adapter import FecResult
    from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600

    class Engine:
        def __init__(self):
            self.calls = 0
        def decode_info(self, payload, raw, soft=None):
            self.calls += 1
            if self.calls <= 320:
                pcm = np.resize(np.array([-6000,6000],np.int16),160)
            else:
                pcm = (6000*np.sin(2*np.pi*np.arange(160)/80)).astype(np.int16)
            return pcm, 'VOICE'

    a,b = [VoicePlayback(Engine(),lambda _:FecResult(bytes(7),0,0)) for _ in range(2)]
    options = dict(speaker_agc=False, noise_suppression=True)
    seen = []
    for i in range(140):
        packet = VoiceBurstPacket(i,2,1,0,1,VOICE_FORMAT_RAW_3600,bytes(36),
                                  dict(crc_ok=True,parity_ok=True,mode=3))
        actual,_ = a.decode(packet,key=123,options=options)
        with patch.object(dsp,'voice_statistics',return_value=None), patch.object(dsp,'key_quality',return_value=False):
            expected,_ = b.decode(packet,key=123,options=options)
        np.testing.assert_array_equal(actual,expected)
        assert list(a.voice_quality) == list(b.voice_quality)
        assert (a.key_mismatch,a.last_reason,a.conceal_run) == (b.key_mismatch,b.last_reason,b.conceal_run)
        np.testing.assert_array_equal(a.plc.history,b.plc.history)
        assert a.engine.calls == b.engine.calls
        seen.append(a.key_mismatch)
    assert True in seen and seen[-1] is False


if __name__ == '__main__':
    test_statistics_exact_int16_and_strides()
    test_quality_thresholds_and_history_exact()
    test_older_library_fallback()
    test_key_rejection_and_recovery_stream()
    print('1004 PCM blocks, key thresholds and fallback: exact; normal exit')
