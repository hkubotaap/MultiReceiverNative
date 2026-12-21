# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exercise the adopted codec through the actual live/offline audio paths."""
import importlib
import time
import wave

import numpy as np
import pytest

from core.audio import independent_ambe, offline_render
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket
import std_t98_multi_audio_service as service
from vendor.ambe2 import bitio, fast


OPTIONS = {"speaker_agc": False, "noise_suppression": False, "hq_resampler": True}


@pytest.fixture(autouse=True)
def default_backend(monkeypatch):
    monkeypatch.delenv("STD_T98_AMBE2_BACKEND", raising=False)


def test_default_uses_phase_and_explicit_reference_choices_are_preserved(monkeypatch):
    engine = independent_ambe.IndependentAmbe()
    assert engine.decoder._phase is True
    assert independent_ambe.backend() == "c"
    engine.decode_clean(bytes(7))
    assert engine.last_meta["profile"] == fast.PHASE_PROFILE_ID
    assert engine.shelf is True
    assert engine.last_meta["render_profile"] == "HR-HIGHBAND-SHELF-v1"
    for choice in ("c", "reference"):
        monkeypatch.setenv("STD_T98_AMBE2_BACKEND", choice)
        assert independent_ambe.IndependentAmbe().decoder._phase is False
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "python")
    assert independent_ambe.backend() == "python"
    assert independent_ambe.IndependentAmbe().decoder.__class__ is independent_ambe._load().Decoder


@pytest.mark.parametrize("failure", [None, ImportError, OSError, AttributeError])
def test_unavailable_phase_falls_back_to_reference_c_then_python(monkeypatch, failure):
    module = independent_ambe._load()
    native = importlib.import_module(f"{module.__name__}.fast")

    def available(phase=False):
        if phase and failure:
            raise failure("phase unavailable")
        return not phase

    monkeypatch.setattr(native, "available", available)
    assert independent_ambe._decoder_class(module) is native.Decoder
    monkeypatch.setattr(native, "available", lambda phase=False: False)
    assert independent_ambe._decoder_class(module) is module.Decoder


def test_older_development_override_can_still_use_reference_c(monkeypatch):
    module = independent_ambe._load()
    native = importlib.import_module(f"{module.__name__}.fast")
    monkeypatch.delattr(native, "PhaseDecoder")
    monkeypatch.setattr(native, "available", lambda: True)
    assert independent_ambe._decoder_class(module) is native.Decoder


def voice_frames(count=4):
    frames = []
    for index in range(count):
        info = [bitio.u_to_info49(bitio.b_to_u((10 * index + k, 3, 12, 42, 5, 2, 1, 2, 3)))
                for k in range(4)]
        frames.append([bitio.info49_to_t49(payload) for payload in info])
    return frames


def make_packet(index, clear, kind="plain", key=123):
    packed = descramble_burst(clear, generate_pn_sequence_196(key)) if kind == "secret" else clear
    clean = [bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(bitio.t49_to_info49(t)))) for t in packed]
    received = clean
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3}
    if kind == "soft":
        received = []
        for block in clean:
            words = bitio.dibit36_to_c(block)
            words[0] ^= 1 << 17
            received.append(bitio.c_to_dibit36(words))
        quality["soft_fec"] = {"blocks": b"".join(clean).hex(), "errors": [[1, 1]] * 4}
    return VoiceBurstPacket(index, 2, int(kind == "secret"), 0, index, VOICE_FORMAT_RAW_3600,
                            b"".join(received), quality)


@pytest.mark.parametrize("kind", ["plain", "soft", "secret"])
@pytest.mark.parametrize("shelf", [False, True])
def test_multi_receiver_live_wav_and_offline_use_phase(tmp_path, kind, shelf):
    # These are the classes instantiated in the receiver's packet loop.
    live = service.VoicePlayback()
    expected, reference = fast.PhaseDecoder(shelf=shelf), fast.Decoder()
    worker = service.RecordingWorker()
    options = {**OPTIONS, "data_dir": str(tmp_path), "min_recording_seconds": 0,
               "record_crc_min_percent": 0, "ambe_high_band_shelf": shelf}
    frames, actual_pcm, phase_pcm, reference_pcm = [], [], [], []
    key = 123 if kind == "secret" else 0
    started = time.time()
    try:
        for index, clear in enumerate(voice_frames()):
            packet = make_packet(index, clear, kind)
            frames.append([packet.payload[n:n + 9] for n in range(0, 36, 9)])
            pcm, _ = live.decode(packet, key, options)
            actual_pcm.append(pcm)
            worker.submit(packet, pcm, options, started + .08 * index)
            for t49 in clear:
                phase_pcm.append(expected.decode_playback(t49, "T49", quality=(int(kind == "soft"), 0, False)).pcm)
                reference_pcm.append(reference.decode_playback(t49, "T49", quality=(int(kind == "soft"), 0, False)).pcm)
    finally:
        worker.close()
    assert worker.error is None
    actual = np.concatenate(actual_pcm)
    np.testing.assert_array_equal(actual, np.concatenate(phase_pcm))
    assert not np.array_equal(actual, np.concatenate(reference_pcm))
    assert live.ambe2.last_meta["profile"] == fast.PHASE_PROFILE_ID
    assert live.ambe2.shelf is shelf
    assert ("render_profile" in live.ambe2.last_meta) is shelf
    paths = list(tmp_path.rglob("*.wav"))
    assert len(paths) == 1
    with wave.open(str(paths[0]), "rb") as stream:
        assert stream.getframerate() == 8000
        assert stream.readframes(stream.getnframes()) == actual.astype("<i2").tobytes()
    rows = [{"sacch": {"crcOK": True}, "rich": {"parityOK": True, "M": 3},
             "soft_fec": make_packet(i, clear, kind).quality.get("soft_fec")}
            for i, clear in enumerate(voice_frames())]
    offline, _ = offline_render.render(frames, rows, key, options, secret=kind == "secret")
    np.testing.assert_array_equal(offline, actual)


def test_live_channel_states_and_missing_frames_use_phase():
    first, second = service.VoicePlayback(), service.VoicePlayback()
    expected = fast.PhaseDecoder(shelf=True)
    clear = voice_frames(1)[0]
    packet = make_packet(0, clear)
    first_pcm, _ = first.decode(packet, 0, OPTIONS)
    for payload in clear:
        expected.decode_playback(payload, "T49", quality=(0, 0, False))
    packet.quality["missed"] = 1
    after_gap, _ = first.decode(packet, 0, OPTIONS)
    gap = first.conceal_missing(1, OPTIONS)
    want_gap = np.concatenate([expected.decode_playback(missing=True).pcm for _ in range(4)])
    want_after = np.concatenate([expected.decode_playback(t, "T49", quality=(0, 0, False)).pcm for t in clear])
    np.testing.assert_array_equal(gap, want_gap)
    np.testing.assert_array_equal(after_gap, want_after)
    packet.quality.pop("missed")
    other_pcm, _ = second.decode(packet, 0, OPTIONS)
    np.testing.assert_array_equal(other_pcm, first_pcm)
    assert first.ambe2.decoder is not second.ambe2.decoder


@pytest.mark.parametrize("kind", ["plain", "secret"])
def test_recording_tool_and_multi_receiver_default_to_phase_plus_shelf_without_options(kind):
    from core.audio.recordings import AudioSettings
    from post_decode import decode_to_pcm

    assert AudioSettings().values["ambe_high_band_shelf"] is True
    clear = voice_frames(1)[0]
    packet = make_packet(0, clear, kind)
    key = 123 if kind == "secret" else 0
    frames = [[packet.payload[n:n + 9] for n in range(0, 36, 9)]]
    reference = fast.PhaseDecoder(shelf=True)
    expected = np.concatenate([reference.decode_playback(t, "T49", quality=(0, 0, False)).pcm for t in clear])
    receiver = service.VoicePlayback()
    pcm, _ = receiver.decode(packet, key, OPTIONS)
    np.testing.assert_array_equal(pcm, expected)
    assert receiver.ambe2.last_meta["render_profile"] == "HR-HIGHBAND-SHELF-v1"
    # Recording tool's normal playback and its live-style playback both use ON
    # when no shelf option is saved or explicitly supplied.
    np.testing.assert_array_equal(np.asarray(decode_to_pcm(frames, key), dtype=np.int16), expected)
    offline, _ = offline_render.render(frames, None, key, OPTIONS, secret=kind == "secret")
    np.testing.assert_array_equal(offline, expected)
    if kind == "secret":
        call = service.SecretReplayCall(2, 1)
        call.secret = True
        try:
            call.append(packet, OPTIONS)
            call.set_key(key)
            assert call.render(call.pop()) == service.VoicePlayback().upsample(expected, hq=True)
        finally:
            call.close()


@pytest.mark.parametrize("shelf", [False, True])
def test_secret_speaker_replay_uses_phase_after_key_arrives(shelf):
    clear = voice_frames(1)[0]
    packet = make_packet(0, clear, "secret")
    call = service.SecretReplayCall(2, 1)
    call.secret = True
    try:
        call.append(packet, {**OPTIONS, "ambe_high_band_shelf": shelf})
        assert call.pop() is None
        call.set_key(123)
        speaker_pcm = call.render(call.pop())
        decoder = fast.PhaseDecoder(shelf=shelf)
        pcm8 = np.concatenate([decoder.decode_playback(t, "T49", quality=(0, 0, False)).pcm for t in clear])
        resampler = service.VoicePlayback()
        assert speaker_pcm == resampler.upsample(pcm8, hq=True)
        assert call._decoder.ambe2.last_meta["profile"] == fast.PHASE_PROFILE_ID
    finally:
        call.close()
