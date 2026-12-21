# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch
import ctypes as ct
import numpy as np
from core.audio import listening_dsp as dsp
from core.audio.voice_playback import VoicePlayback
from core.audio.ambe_adapter import FecResult
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600


def test_block_policy_all_actions_and_boundaries():
    assert hasattr(dsp.library(), 'listening_dsp_block_policy')
    actions = (None, 'VOICE', 'REPEAT', 'MUTED', 'ERASURE', 'UNAVAILABLE', 'ERROR', 'UNSUPPORTED', 'OTHER')
    for action, bits, run in product(actions, range(64), (0, 1, 2, 3, 5, 6, 20)):
        mute, squelch, crc, pitch, good, error = [bool(bits & (1 << i)) for i in range(6)]
        c = SimpleNamespace(conceal_run=run, last_good=np.zeros(160, np.int16) if good else None)
        bad = action in ('REPEAT', 'MUTED', 'ERASURE', 'UNAVAILABLE', 'ERROR', 'UNSUPPORTED')
        held = bool(mute or bad or error)
        end = run
        if mute or action in ('UNAVAILABLE', 'ERROR', 'UNSUPPORTED'):
            op = 0
        elif not squelch:
            op = 1
        elif not bad:
            op, end = 2, 0
        else:
            end += 1
            op = 3 if crc and end <= 3 else 4 if crc and pitch else 5 if crc and good and end <= 6 else 6
        assert dsp.block_policy(c, action, mute, squelch, crc, pitch, error) == (op, held, end)
        assert c.conceal_run == run  # The caller commits after successful policy evaluation.
    out = (ct.c_int64*3)(99, 98, 97)
    assert dsp.library().listening_dsp_block_policy(2, 1, 2**63-1, out) == -1
    assert list(out) == [99, 98, 97]
    c.conceal_run = 2**80
    assert dsp.block_policy(c, 'REPEAT', False, True, True, True, False) is None


class Engine:
    def __init__(self):
        self.action = 'VOICE'
        self.calls = 0
    def decode_raw(self, block, soft=None):
        self.calls += 1
        x = np.arange(160) + self.calls * 160
        return (6000*np.sin(2*np.pi*x/57)).astype(np.int16), self.action


def test_block_stream_matches_reference_pcm_state():
    ea, eb = Engine(), Engine()
    a, b = [VoicePlayback(e, lambda _: FecResult(bytes(7), 0, 6)) for e in (ea, eb)]
    rng = np.random.default_rng(7)
    for i in range(180):
        action = ['VOICE']*4 + ['REPEAT']*3 + ['MUTED', 'ERASURE', 'UNAVAILABLE', 'ERROR', 'UNSUPPORTED']
        ea.action = eb.action = action[i % len(action)]
        options = dict(speaker_agc=True, noise_suppression=bool(rng.integers(2)),
                       crc_concealment=bool(rng.integers(2)), pitch_plc=bool(rng.integers(2)))
        packet = VoiceBurstPacket(i, 2, 0, 0, 1, VOICE_FORMAT_RAW_3600, bytes(36),
                                  dict(crc_ok=True, parity_ok=True, mode=3))
        x, _ = a.decode(packet, options=options)
        with patch.object(dsp, 'block_policy', return_value=None):
            y, _ = b.decode(packet, options=options)
        np.testing.assert_array_equal(x, y)
        assert ea.calls == eb.calls
        assert (a.conceal_run, a.plc.lost, a.plc.position, a.plc.period, a.plc.periods) == (b.conceal_run, b.plc.lost, b.plc.position, b.plc.period, b.plc.periods)
        np.testing.assert_array_equal(a.plc.history, b.plc.history)
        assert (a.last_good is None) == (b.last_good is None)
        if a.last_good is not None:
            np.testing.assert_array_equal(a.last_good, b.last_good)
        assert (a.agc.gain, a.agc.env, a.agc.fast_left) == (b.agc.gain, b.agc.env, b.agc.fast_left)
        assert a.recording_actions == b.recording_actions


if __name__ == '__main__':
    test_block_policy_all_actions_and_boundaries()
    test_block_stream_matches_reference_pcm_state()
    print('4032 policy combinations and 720 decoded blocks: exact; normal exit')
