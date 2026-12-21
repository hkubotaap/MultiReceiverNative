# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio import ralcwi_preview as preview
from core.audio.recordings import AudioSettings
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600



@pytest.fixture(scope="module")
def backend():
    return preview.prepare_backend(wait=True)


@pytest.fixture(scope="module")
def payload():
    root = Path(__file__).resolve().parents[2]
    plan = json.loads((root/"research/ralcwi/results/packet_hold_oracle_20261030/experiment.json").read_text())
    return bytes.fromhex(next(h["payload_hex"] for h in plan["schedule"] if h["hold_id"] == "marker_pitch14_short"))


def packet(payload, index=0, call_stat=0, msg_type=1, channel=42, station="200100001"):
    return VoiceBurstPacket(index, channel, call_stat, 0, index, VOICE_FORMAT_RAW_3600, payload,
        {"codec": "ralcwi", "crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0,
         "csm": station, "sacch": {"MsgType": msg_type, "CallStat": call_stat, "BitErrors": 0}})


def test_live_preview_is_explicit_opt_in_and_polls_a_real_boolean(tmp_path):
    path = tmp_path/"audio.json"
    settings = AudioSettings(path, tmp_path)
    assert settings.poll(0)["ralcwi_pitch_preview"] is False
    path.write_text(json.dumps({"ralcwi_pitch_preview": True}))
    assert settings.poll(1)["ralcwi_pitch_preview"] is True
    path.write_text(json.dumps({"ralcwi_pitch_preview": "false"}))
    assert settings.poll(2)["ralcwi_pitch_preview"] is True


def test_live_preview_outputs_known_pitch_after_quality_run_without_ambe(backend, payload, monkeypatch):
    from core.audio.voice_playback import VoicePlayback
    monkeypatch.setattr(VoicePlayback, "_engine", lambda *_: pytest.fail("AMBE was instantiated"))
    call = preview.PreviewCall(backend)
    output = [call.feed(packet(payload, i)) for i in range(5)]
    assert all(len(p) == 640 for p in output)
    assert not any(p.any() for p in output[:3]) and output[3].any()
    assert "会話復号未対応" in call.last_reason
    x = np.concatenate(output[3:]).astype(float)
    from scipy.signal import correlate
    correlation = correlate(x, x, mode="full")[len(x)-1:]
    lag = np.argmax(correlation[45:60])+45
    assert abs(8000/lag-157.33) < 2


def test_private_and_pending_calls_never_produce_preview_audio(backend, payload):
    for msg_type, call_stat in ((10, 0), (1, 1)):
        call = preview.PreviewCall(backend)
        output = [call.feed(packet(payload, i, call_stat=call_stat, msg_type=msg_type)) for i in range(8)]
        output.append(call.finish())
        assert not any(p.any() for p in output)


def test_background_loading_does_not_block_live_arrival(payload, monkeypatch):
    monkeypatch.setattr(preview, "prepare_backend", lambda: None)
    pcm, reason = preview.LivePreview().feed(packet(payload), 1.)
    assert pcm is None and "読込中" in reason


def test_live_call_identity_resets_and_idle_flush_occurs_once(backend, payload):
    manager = preview.LivePreview()
    for i in range(5): manager.feed(packet(payload, i), i*.08)
    assert len(list(manager.idle(.7))) == 1
    assert list(manager.idle(.8)) == []
    pcm, reason = manager.feed(packet(payload, 5, station="different"), .9)
    assert not pcm.any() and "品質" in reason


def test_recorded_preview_and_muted_quality_results_are_reported(backend):
    root = Path(__file__).resolve().parents[2]
    derived = root/"research/ralcwi/results/external_decoder_20261030/derived_IQ_test_recording/offline_demod_022808.t98raw"
    pcm, summary = preview.render_recording(derived)
    assert summary["accepted_packets"] == 292 and summary["preview_rendered_frames"] == 938
    assert summary["sample_rate"] == 44100 and pcm.any()
    assert not summary["compatible_speech_decoder"]
    cancelled, report = preview.render_recording(derived, cancelled=lambda: True)
    assert cancelled is report is None


def test_speech_denoiser_does_not_remove_preview_tones_or_change_normal_path(monkeypatch):
    from std_t98_multi_audio_service import AudioOutputWorker, _mix_pcm_chunks
    worker = AudioOutputWorker(None, None, True, 1.)
    normal = np.full(3840, 1000, np.int16).tobytes()
    tone = np.full(3840, 2000, np.int16).tobytes()
    seen = []
    monkeypatch.setattr(worker, "_denoise", lambda data: seen.append(data) or bytes(len(data)))
    worker.preview_channels = frozenset({42})
    result, denoised = worker._speaker_chunk([(42, tone)], {})
    assert result == tone and not denoised and seen == []
    result, denoised = worker._speaker_chunk([(1, normal)], {})
    assert not np.frombuffer(result, np.int16).any() and seen == [normal] and denoised
    monkeypatch.setattr(worker, "_denoise", lambda data: data)
    result, _ = worker._speaker_chunk([(1, normal), (42, tone)], {})
    expected = np.frombuffer(_mix_pcm_chunks([normal, tone], 1.), np.int16)
    assert np.max(abs(np.frombuffer(result, np.int16).astype(int)-expected.astype(int))) <= 2
