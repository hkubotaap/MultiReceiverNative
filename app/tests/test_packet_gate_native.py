# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from core.audio import listening_dsp as dsp
from core.audio.voice_playback import VoicePlayback
from core.audio.ambe_adapter import FecResult
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600


def reference_gate(c, listening, key, noise, mask):
    low = c.quality_target == 0.0 and c.quality_gain == 0.0
    squelch = not listening and noise
    unknown = c.secret is None
    locked = unknown or (c.secret is True and not key) or c.key_mismatch
    wait = unknown or (c.secret is True and not key)
    mute = low or c.in_data or wait or (squelch and c.key_mismatch)
    reason = ('Data' if c.in_data or not any(mask) else 'Reception muted' if low or c.quality_target == 0.0
        else 'Key mismatch' if squelch and c.key_mismatch else 'Call state pending' if unknown
        else 'Key required' if wait else 'Reception attenuated' if c.quality_low else 'Playing')
    return bool(squelch), bool(mute), bool(low or c.in_data or locked), bool((mute and not c.key_mismatch) or not any(mask)), reason


def reference_loss(missed, prefed, maximum):
    return max(0, min(maximum, max(0, int(missed or 0))) - prefed)


def test_gate_all_conditions():
    assert hasattr(dsp.library(), 'listening_dsp_packet_gate')
    levels = [(0., 0.), (0., .5), (.5, 0.), (1., 1.), (np.nan, 1.)]
    for secret, bits, key, levels_pair in product((None, False, True), range(64), (0, 123), levels):
        listening, noise, data, voice, mismatch, low = [bool(bits & (1 << i)) for i in range(6)]
        c = SimpleNamespace(secret=secret, in_data=data, key_mismatch=mismatch,
            quality_low=low, quality_target=levels_pair[0], quality_gain=levels_pair[1])
        mask = [True, False, True, False] if voice else [False]*4
        assert dsp.packet_gate(c, listening, key, noise, mask) == reference_gate(c, listening, key, noise, mask)
    c.secret = 1  # Legacy identity checks are preserved through the fallback.
    assert dsp.packet_gate(c, False, 0, True, mask) is None
    out = (ct.c_uint32*2)(99, 98)
    assert dsp.library().listening_dsp_packet_gate(4, 0, 0., 0., 0, out) == -1
    assert list(out) == [99, 98]


def test_loss_conversion_limits_and_fallback():
    missed_values = (None, False, True, -5, 0, 2, 20, 2**63-1, 2**100, -(2**100), '3', 2.9, '')
    for missed, prefed, maximum in product(missed_values, (0, 1, 12, 50, 2**100), (0, 12)):
        assert dsp.pending_loss(missed, prefed, maximum) == reference_loss(missed, prefed, maximum)
    for missed in ('bad', float('nan'), float('inf')):
        try:
            reference_loss(missed, 0, 12)
        except (ValueError, OverflowError) as expected:
            try:
                dsp.pending_loss(missed, 0, 12)
            except type(expected):
                pass
            else:
                raise AssertionError('conversion exception was suppressed')
    with patch.object(dsp, 'library', return_value=None):
        assert dsp.pending_loss(20, 2, 12) == 10
    value = ct.c_int64(99)
    assert dsp.library().listening_dsp_pending_loss(2, -1, 12, ct.byref(value)) == -1
    assert value.value == 99


class Engine:
    def __init__(self):
        self.calls = []
    def decode_raw(self, raw, soft=None):
        self.calls.append(('raw', bytes(raw)))
        return np.full(160, 1200, np.int16), 'VOICE'
    def decode_info(self, payload, raw, soft=None):
        self.calls.append(('secret', bytes(payload)))
        return np.full(160, -2200, np.int16), 'VOICE'
    def missing(self, count):
        self.calls.append(('missing', count))
        return np.full(count*160, 550, np.int16)


def test_packet_stream_pcm_state_and_codec_calls():
    rng = np.random.default_rng(43)
    ea, eb = Engine(), Engine()
    a, b = [VoicePlayback(e, lambda _: FecResult(bytes(7), 0, 0)) for e in (ea, eb)]
    for i in range(240):
        options = dict(speaker_agc=False, listen_preserve_audio=bool(rng.integers(2)),
            noise_suppression=bool(rng.integers(2)), rich_undefined_as_voice=True,
            playback_quality_min_percent=0)
        q = dict(crc_ok=bool(rng.integers(2)), parity_ok=bool(rng.integers(2)),
            mode=int(rng.integers(8)), missed=int(rng.integers(16)), sacch={'MsgType':int(rng.choice([0,1,2,10]))})
        packet = VoiceBurstPacket(i, 2, int(rng.integers(2)), 0, 1,
            VOICE_FORMAT_RAW_3600, bytes(range(9))*4, q)
        key = int(rng.choice([0, 123]))
        mismatch = bool(rng.integers(2))
        a.key_mismatch = b.key_mismatch = mismatch
        prefed = int(rng.integers(15))
        a.ambe2_prefed = b.ambe2_prefed = prefed
        x, packed_a = a.decode(packet, key, options)
        with patch.object(dsp, 'packet_gate', return_value=None), patch.object(dsp, 'pending_loss', side_effect=reference_loss):
            y, packed_b = b.decode(packet, key, options)
        np.testing.assert_array_equal(x, y)
        assert packed_a == packed_b and ea.calls == eb.calls
        for name in ('secret', 'key_mismatch', 'last_reason', 'recording_actions', 'conceal_run', 'ambe2_prefed', 'in_data', 'data_run'):
            assert getattr(a, name) == getattr(b, name), (i, name)
        assert (a.ambe2_lost_pcm is None) == (b.ambe2_lost_pcm is None)
        if a.ambe2_lost_pcm is not None:
            np.testing.assert_array_equal(a.ambe2_lost_pcm, b.ambe2_lost_pcm)
        np.testing.assert_array_equal(a.plc.history, b.plc.history)


if __name__ == '__main__':
    test_gate_all_conditions()
    test_loss_conversion_limits_and_fallback()
    test_packet_stream_pcm_state_and_codec_calls()
    print('gate 1920 combinations, loss boundaries, 240 packets: exact; normal exit')
