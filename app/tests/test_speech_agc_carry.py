# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import functools

import numpy as np

from core.audio.ambe_adapter import FecResult
from core.audio.secret_replay import SecretReplayCall
from core.audio.voice_playback import INITIAL_SPEECH_AGC_GAIN, SpeechAgc, VoicePlayback
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600


class Engine:
    def decode_raw(self, block, soft_block=None):
        return np.full(160, 800, np.int16), "VOICE"
    def decode_info(self, payload, raw_block, soft_block=None):
        return np.full(160, 800, np.int16), "VOICE"
    def decode_clean(self, payload):
        return np.full(160, 800, np.int16), "VOICE"
    def missing(self, frames20):
        return np.zeros(frames20 * 160, np.int16)


def playback(gain=1.0):
    return VoicePlayback(Engine(), lambda _: FecResult(b"\0" * 7, 0, 0), agc_gain=gain)


def packet():
    return VoiceBurstPacket(1, 2, 0, 0, 1, VOICE_FORMAT_RAW_3600, bytes(range(9)) * 4,
                            {"crc_ok": True, "parity_ok": True, "mode": 3})


def test_speech_agc_start_gain():
    assert SpeechAgc().gain == 1.0
    assert SpeechAgc(2.5).gain == 2.5
    assert 2.5 < INITIAL_SPEECH_AGC_GAIN < 4.0       # about +10 dB


def test_continued_gain_makes_the_call_start_as_loud_as_its_body():
    # First burst of a new call: a channel whose speech gain had settled near
    # the level of this signal starts there instead of at 1x.
    fresh, _ = playback().decode(packet(), options={"speaker_agc": True})
    settled = playback(gain=4.0)
    carried, _ = settled.decode(packet(), options={"speaker_agc": True})
    first = slice(0, 160)  # the first 20 ms, before a 1x start has ramped up
    assert np.abs(carried[first]).mean() > 2.5 * np.abs(fresh[first]).mean()


def test_secret_replay_decoder_uses_the_carried_gain():
    call = SecretReplayCall(3, 1, decoder_factory=functools.partial(
        VoicePlayback, Engine(), lambda _: FecResult(b"\0" * 7, 0, 0), agc_gain=3.7))
    decoder = call._decoder_factory()
    assert decoder.agc.gain == 3.7
    call.close()
