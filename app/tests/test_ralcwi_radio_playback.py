# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Regression checks for real radio audio, packet-independent monitoring and complete synth WAVs."""
from dataclasses import replace
import json
import time
from types import SimpleNamespace
import wave

import numpy as np
import pytest

import key_tool
from core.audio import radio_reference, ralcwi_synth
from core.audio.radio_reference import recorded_radio_path, read_recorded_radio
from core.audio.recordings import CallRecording
from core.protocol.voice_codec import UnsupportedVoiceCodecError, RALCWI_RECORDING_MESSAGE
from test_key_tool_ui import tool
from test_radio_reference import open_input
from test_ralcwi_receive import captured, voice_packet


def save_wav(path, pcm, rate=44100):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.astype('<i2').tobytes())


@pytest.mark.parametrize('layout', ['dated', 'flat', 'sibling'])
def test_finds_exact_paired_radio_and_preserves_original_samples(tmp_path, layout):
    base = '20261103_154100_ch42_unique_ralcwi'
    if layout == 'dated':
        raw = tmp_path / 'raw/2026-11-03' / (base + '.t98raw')
        target = tmp_path / 'rec/2026-11-03' / (base + '_radio.wav')
    elif layout == 'flat':
        raw = tmp_path / 'raw' / (base + '.t98raw')
        target = tmp_path / 'rec' / (base + '_radio.wav')
    else:
        raw = tmp_path / (base + '.t98raw')
        target = tmp_path / (base + '_radio.wav')
    pcm = np.arange(-2000, 2000, dtype=np.int16)
    save_wav(target, pcm)
    save_wav(target.with_name('another_radio.wav'), np.zeros(100, np.int16))
    assert recorded_radio_path(raw) == target
    actual, rate = read_recorded_radio(target)
    assert rate == 44100
    np.testing.assert_array_equal(actual, pcm)


def test_live_radio_is_drained_during_rf_packet_gaps_and_tail_expires(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(radio_reference.time, 'monotonic', lambda: now[0])
    source, stream = open_input()
    try:
        stream.feed(np.full(800, 101, np.int16))
        source.take(42)  # one RF packet activates the channel
        for elapsed in (.08, .16, .24, .32, .41):
            now[0] = 100 + elapsed
            stream.feed(np.full(640, 123, np.int16))
            out = list(source.poll_monitors(.4))
            assert len(out) == 1 and out[0][0] == 42
            # Streaming interpolation can move one sample across chunk boundaries.
            assert abs(len(out[0][1]) - 2 * 3840) <= 2
            assert np.all(np.frombuffer(out[0][1], '<i2')[6:] == 123)
        stream.feed(np.full(640, 999, np.int16))
        assert list(source.poll_monitors(.4)) == []  # polling must never refresh RF activity
    finally:
        source.close()


def test_library_plays_radio_samples_without_calling_test_synthesis(tool, tmp_path, captured, monkeypatch):
    monkeypatch.setattr(key_tool, 'ralcwi_decode_enabled', lambda _: False)
    packet = voice_packet(captured, monkeypatch)
    rec = CallRecording(tmp_path, packet, 351287500, time.time())
    rec.write(packet, np.zeros(640, np.int16), time.time())
    rec.close()
    radio = rec.final_paths[2].with_name(rec.path.stem + '_radio.wav')
    pcm = np.arange(-1000, 1000, dtype=np.int16)
    save_wav(radio, pcm)
    monkeypatch.setattr(key_tool, 'render_ralcwi_recording', lambda *a, **kw: pytest.fail('real audio must win'))
    monkeypatch.setattr(key_tool.threading, 'Thread', lambda **kw: SimpleNamespace(start=kw['target']))
    tool._post = lambda fn: fn()
    played = []
    tool._render_and_play = lambda audio, rate: played.append((audio.copy(), rate))
    tool._file_load_failed(tool._file_gen, str(rec.path), UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert '無線機音声' in tool.playbtn.cget('text')
    tool._toggle_play()
    assert len(played) == 1 and played[0][1] == 44100
    np.testing.assert_array_equal(played[0][0], pcm)
    assert '無線機の受信音' in tool.play_source.cget('text')


def test_empty_radio_file_is_reported_and_never_replaced_with_synthesis(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, 'ralcwi_decode_enabled', lambda _: False)
    raw = tmp_path / 'empty_ralcwi.t98raw'
    save_wav(raw.with_name(raw.stem + '_radio.wav'), np.zeros(0, np.int16))
    tool.curpath = tool._ralcwi_path = str(raw)
    tool._post = lambda fn: fn()
    monkeypatch.setattr(key_tool.threading, 'Thread', lambda **kw: SimpleNamespace(start=kw['target']))
    monkeypatch.setattr(key_tool, 'render_ralcwi_recording', lambda *a, **kw: pytest.fail('must report damaged real audio'))
    errors = []
    tool._decode_failed = lambda gen, error: errors.append(str(error))
    tool._play_ralcwi_preview()
    assert len(errors) == 1 and '保存途中' in errors[0]


def test_recorded_synth_includes_loss_time_and_final_packet_without_live_pcm(tmp_path, captured, monkeypatch):
    packet = voice_packet(captured, monkeypatch)
    rec = CallRecording(tmp_path, packet, 351287500, time.time(), ralcwi_audio=True)
    for i in range(5):
        quality = {**packet.quality, 'missed': 3 if i == 2 else 0,
                   'playback': {'actions': ['UNAVAILABLE'] * 4, 'reason': 'RALCWI（無線機の受信音）'}}
        rec.write(replace(packet, quality=quality), np.zeros(0, np.int16), time.time())
    rec.close()
    expected, report = ralcwi_synth.render_recording(rec.path)
    assert len(expected) == (5 + 3) * 640 and report['lost'] == 3
    with wave.open(str(rec.final_paths[2])) as wav:
        actual = np.frombuffer(wav.readframes(wav.getnframes()), '<i2')
    np.testing.assert_array_equal(actual, expected)
    rows = [json.loads(line) for line in rec.edu_path.read_text(encoding='utf-8').splitlines()]
    assert all(row['playback']['source'] == 'ralcwi_synth' and row['playback']['actions'] == [] for row in rows)
    assert rec.samples_written == len(actual)


@pytest.mark.parametrize('frames,kept', [(12, False), (13, True)])
def test_minimum_recording_uses_call_duration_even_without_live_pcm(tmp_path, captured, monkeypatch, frames, kept):
    packet = voice_packet(captured, monkeypatch)
    rec = CallRecording(tmp_path, packet, 351287500, time.time(), min_duration_seconds=1, ralcwi_audio=True)
    for _ in range(frames):
        rec.write(packet, np.zeros(0, np.int16), time.time())
    rec.close()
    assert rec.kept is kept
    assert rec.final_paths[0].is_file() is kept
