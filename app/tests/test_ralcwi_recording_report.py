# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認の RALCWI 再生レポート: every decoder segment of a call is reported, not only the last."""
import numpy as np
import pytest

from core.audio import ralcwi_codec


def test_explicit_secret_trial_recovers_reference_packets(tmp_path, monkeypatch):
    from core.audio.ralcwi_receiver import TRIAL_XOR_00002_TO_00001, render_recording

    raw = tmp_path / 'call_ralcwi.t98raw'
    raw.write_bytes(bytes(52))
    source = voiced_packets(12)
    rows = [dict(type='frame', F=1, codec='ralcwi', missed=0, rich=dict(parityOK=True, M=3),
                 sacch=dict(crcOK=True, callStat=0, msgType=0)) for _ in source]
    packets = source
    monkeypatch.setattr('core.analysis.ralcwi_recording.read_frames',
                        lambda path: [[p[i:i + 9] for i in range(0, 36, 9)] for p in packets])
    monkeypatch.setattr('core.audio.ralcwi_synth.paired_edu', lambda path: tmp_path / 'call.jsonl')
    monkeypatch.setattr('core.analysis.recording_quality.load_rows', lambda path, cancelled=None: (rows, 0))
    reference, _ = render_recording(raw)
    for row in rows[1::2]:
        row['sacch'].update(msgType=10, userCode=0, makerCode=101)
    with pytest.raises(ValueError, match='試聴キー'):
        render_recording(raw)
    pcm, info = render_recording(raw, trial_key=1)
    np.testing.assert_array_equal(pcm, reference)
    assert info['trial_key'] == info['reference_key'] == 1
    packets = [bytes(a ^ b for a, b in zip(p, TRIAL_XOR_00002_TO_00001)) for p in source]
    pcm, info = render_recording(raw, trial_key=2)
    np.testing.assert_array_equal(pcm, reference)
    assert info['trial_key'] == 2 and info['reference_key'] == 1
    with pytest.raises(ValueError, match='00001と00002'):
        render_recording(raw, trial_key=3)


def voiced_packets(count=12):
    """Encoder output for a steady 150 Hz vowel: packets that pass the checks and carry voice."""
    encoder = ralcwi_codec.require().Encoder()
    t = np.arange(640 * count) / 8000
    pcm = 8000 * sum(np.sin(2 * np.pi * 150 * k * t) / k for k in range(1, 8))
    return [encoder.encode(pcm[i:i + 640]) for i in range(0, len(pcm), 640)]


def test_playback_report_sums_every_decoder_segment(tmp_path, monkeypatch):
    """A data/privacy boundary mid-call replaces the decoder."""
    blocks = [[p[i:i + 9] for i in range(0, 36, 9)] for p in voiced_packets(12)]
    rows = [dict(type='frame', F=1, codec='ralcwi', missed=0, rich=dict(parityOK=True, M=0 if i == 6 else 3),
                 sacch=dict(crcOK=True, callStat=0, msgType=0)) for i in range(len(blocks))]
    raw = tmp_path / 'call_ralcwi.t98raw'
    raw.write_bytes(bytes(52))
    monkeypatch.setattr('core.analysis.ralcwi_recording.read_frames', lambda path: blocks)
    monkeypatch.setattr('core.audio.ralcwi_synth.paired_edu', lambda path: tmp_path / 'call.jsonl')
    monkeypatch.setattr('core.analysis.recording_quality.load_rows', lambda path, cancelled=None: (rows, 0))
    from core.audio.ralcwi_receiver import render_recording
    pcm, report = render_recording(raw)
    assert report['segments'] == 2 and report['edu'] is True
    assert report['packets'] == len(blocks) - 1      # the data frame is muted, not decoded
    assert report['valid'] == len(blocks) - 1 and report['voiced_subframes'] > 0
    # The boundary discards the first segment's 80 ms look-ahead by design (privacy/data boundary rule).
    assert len(pcm) == (len(blocks) - 1) * 640


def test_call_ending_on_a_data_frame_still_plays(tmp_path, monkeypatch):
    """記録確認 refused a call whose last frame was a voice/data boundary (2026-11-06 18:41:21 CH15)."""
    blocks = [[p[i:i + 9] for i in range(0, 36, 9)] for p in voiced_packets(10)]
    rows = [dict(type='frame', F=1, codec='ralcwi', missed=0, rich=dict(parityOK=True, M=0 if i == 9 else 3),
                 sacch=dict(crcOK=True, callStat=0, msgType=0)) for i in range(len(blocks))]
    raw = tmp_path / 'call_ralcwi.t98raw'
    raw.write_bytes(bytes(52))
    monkeypatch.setattr('core.analysis.ralcwi_recording.read_frames', lambda path: blocks)
    monkeypatch.setattr('core.audio.ralcwi_synth.paired_edu', lambda path: tmp_path / 'call.jsonl')
    monkeypatch.setattr('core.analysis.recording_quality.load_rows', lambda path, cancelled=None: (rows, 0))
    from core.audio.ralcwi_receiver import render_recording
    pcm, report = render_recording(raw)
    assert 'error' not in report and report['segments'] == 1 and report['valid'] == 9
    assert np.sqrt(np.mean(pcm.astype(float) ** 2)) > 100


def test_call_without_any_decodable_segment_reports_the_reason(tmp_path, monkeypatch):
    blocks = [[p[i:i + 9] for i in range(0, 36, 9)] for p in voiced_packets(3)]
    rows = [dict(type='frame', F=1, codec='ralcwi', missed=0, rich=dict(parityOK=True, M=0),
                 sacch=dict(crcOK=True, callStat=0, msgType=0)) for _ in blocks]
    raw = tmp_path / 'call_ralcwi.t98raw'
    raw.write_bytes(bytes(52))
    monkeypatch.setattr('core.analysis.ralcwi_recording.read_frames', lambda path: blocks)
    monkeypatch.setattr('core.audio.ralcwi_synth.paired_edu', lambda path: tmp_path / 'call.jsonl')
    monkeypatch.setattr('core.analysis.recording_quality.load_rows', lambda path, cancelled=None: (rows, 0))
    from core.audio.ralcwi_receiver import render_recording
    _, report = render_recording(raw)
    assert report['segments'] == 0 and report.get('error')
