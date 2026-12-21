# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Receiver integration only: synthetic payloads and file lifecycle, no RF/audio scoring."""
from dataclasses import replace
import hashlib
import json
import wave
from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio import independent_ralcwi as native
from core.audio import ralcwi_codec
from core.audio.ralcwi_receiver import LiveRalcwi, render_recording
from core.audio.recordings import CallRecording, AudioSettings
from core.audio.voice_playback import VoicePlayback
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600


@pytest.fixture
def payload():
    m = ralcwi_codec.require().load_model()
    return m.pack([60]*4, [18]*4, [True]*4, [(1, 0, 0)]*4)


def packet(payload, index=0, channel=42, station='test', call_stat=0, msg_type=1, missed=0):
    return VoiceBurstPacket(index, channel, call_stat, 0, index, VOICE_FORMAT_RAW_3600, payload,
                            dict(codec='ralcwi', crc_ok=True, parity_ok=True, mode=3, missed=missed,
                                 csm=station, sacch={'MsgType': msg_type, 'CallStat': call_stat}))


def test_default_decoder_dispatch_and_final_flush_without_ambe(payload, monkeypatch):
    d = VoicePlayback()
    monkeypatch.setattr(d, '_engine', lambda *a: pytest.fail('AMBE decoder instantiated'))
    outputs = [d.decode(packet(payload, i), options={'speaker_agc': False})[0] for i in range(4)]
    assert len(outputs[0]) == 0
    assert all(len(a) == 640 for a in outputs[1:])
    outputs.append(d.finish_ralcwi({'speaker_agc': False}))
    assert len(np.concatenate(outputs)) == 4*640
    assert not d.finish_ralcwi().any()
    assert d.ralcwi_metadata['model_sha256'] == native.IndependentRalcwi().metadata['model_sha256']
    assert d.ralcwi_metadata['hardware_evaluation'] == 'on_hold'
    assert d.ralcwi_metadata['compatible_speech_decoder'] is False


@pytest.mark.parametrize('backend', ['c', 'python'])
def test_loss_is_counted_once_and_final_packet_is_written(payload, monkeypatch, backend):
    monkeypatch.setenv('RALCWI_BACKEND', backend)
    d = VoicePlayback()
    outputs = [d.decode(packet(payload, 0, missed=9), options={'speaker_agc': False})[0],
               d.decode(packet(payload, 1, missed=2), options={'speaker_agc': False})[0],
               d.finish_ralcwi({'speaker_agc': False})]
    assert len(np.concatenate(outputs)) == 4*640
    assert d.ralcwi_metadata['lost'] == 2
    assert d.ralcwi_metadata['backend'] == backend


@pytest.mark.parametrize('call_stat,msg_type,mode,enabled,reason', [
    (1, 1, 3, True, '秘話未対応'), (0, 10, 3, True, '通話識別待ち'),
    (0, 1, 0, True, 'Data'), (0, 1, 2, True, '音声・データ混在'),
    (0, 1, 3, False, '再生OFF')])
def test_unsupported_states_never_construct_a_codec(payload, monkeypatch, call_stat, msg_type, mode, enabled, reason):
    monkeypatch.setattr(native, 'IndependentRalcwi', lambda *a: pytest.fail('muted packet initialized codec'))
    d = VoicePlayback()
    p = packet(payload, call_stat=call_stat, msg_type=msg_type)
    p = replace(p, quality={**p.quality, 'mode': mode})
    pcm, _ = d.decode(p, options={'ralcwi_decode': enabled})
    assert len(pcm) == 640 and not pcm.any() and reason in d.last_reason
    assert not d.finish_ralcwi().any()


def test_privacy_transition_drops_pending_plaintext_and_never_invokes_ambe(payload, monkeypatch):
    d = VoicePlayback()
    monkeypatch.setattr(d, '_engine', lambda *a: pytest.fail('AMBE invoked'))
    d.decode(packet(payload))
    muted, _ = d.decode(packet(payload, 1, call_stat=1))
    assert not muted.any() and d.ralcwi is None and not d.finish_ralcwi().any()
    first, _ = d.decode(packet(payload, 2))
    assert len(first) == 0


def test_channels_station_change_resampler_and_idle_flush_are_isolated(payload):
    live = LiveRalcwi()
    options = {'speaker_agc': False}
    for channel in (41, 42):
        a, _ = live.feed(packet(payload, channel=channel), 1., options)
        assert len(a) == 0
        b, _ = live.feed(packet(payload, 1, channel=channel), 1.08, options)
        assert len(b) == 640
        live.upsample(channel, b, options)
    other = live.calls[41]
    old = live.calls[42]
    a, _ = live.feed(packet(payload, 2, station='new'), 1.16, options)
    assert len(a) == 0 and live.calls[42] is not old and live.calls[42].converter is None
    assert live.calls[41] is other
    assert sorted((ch, len(p)) for ch, p in live.idle(1.5)) == [(41, 640), (42, 640)]
    assert list(live.idle(1.6)) == []
    list(live.idle(4.))
    assert not live.calls


def test_default_recording_and_offline_playback_have_identical_timeline_and_pcm(tmp_path, payload):
    p = packet(payload)
    rec = CallRecording(tmp_path, p, 351287500, 100., ralcwi_decode=True)
    for i in range(4):
        rec.write(packet(payload, i, missed=2 if i == 2 else 0), np.zeros(0, np.int16), 100+i*.08)
    rec.close()
    expected, report = render_recording(rec.path)
    with wave.open(str(rec.final_paths[2])) as w:
        actual = np.frombuffer(w.readframes(w.getnframes()), '<i2')
    np.testing.assert_array_equal(actual, expected)
    assert len(actual) == 6*640 and report['lost'] == 2
    rows = [json.loads(line) for line in rec.edu_path.read_text(encoding='utf-8').splitlines()]
    assert all(r['playback']['source'] == 'ralcwi_decoder' for r in rows)
    assert all(r['playback']['decoder']['hardware_evaluation'] == 'on_hold' for r in rows)
    assert rec.path.read_bytes()[49] == 1


def test_secret_offline_file_is_not_decoded_as_plaintext(tmp_path, payload):
    p = packet(payload, call_stat=1)
    rec = CallRecording(tmp_path, p, 351287500, 100., ralcwi_decode=True)
    rec.write(p, np.zeros(0, np.int16), 100.)
    rec.close()
    with pytest.raises(ValueError, match='秘話'):
        render_recording(rec.path)


def save_table(path, edit=None):
    module = ralcwi_codec.require()
    with np.load(module.__path__[0]+'/ralcwi_v1.npz') as z:
        values = {k: z[k] for k in z.files}
    if edit is not None:
        edit(values)
    np.savez(path, **values)


def test_table_updates_apply_to_new_calls_and_keep_active_calls_pinned(tmp_path, payload):
    path = tmp_path/'custom.npz'
    save_table(path)
    options = {'ralcwi_model_path': str(path)}
    old = native.IndependentRalcwi(options)
    old_hash = old.metadata['model_sha256']
    old.feed(payload)
    save_table(path, lambda z: z.update(table=z['table']+2))
    new = native.IndependentRalcwi(options)
    assert new.metadata['model_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert new.metadata['model_sha256'] != old_hash
    assert old.metadata['model_sha256'] == old_hash
    np.testing.assert_allclose(new.table.model.table, old.table.model.table+2)
    assert len(old.feed(payload)) == 640


@pytest.mark.parametrize('problem', ['out_of_bounds', 'nonfinite', 'shape', 'corrupt'])
def test_bad_table_is_rejected_without_stopping_other_channels(tmp_path, payload, problem):
    path = tmp_path/'bad.npz'
    def damage(z):
        if problem == 'out_of_bounds': z['fine1'] = np.array([999]*4)
        if problem == 'nonfinite': z['table'][0, 0, 0, 0] = np.nan
        if problem == 'shape': z['base_payload'] = np.zeros(1, np.uint8)
    if problem == 'corrupt': path.write_bytes(b'broken npz')
    else: save_table(path, damage)
    broken = VoicePlayback()
    pcm, _ = broken.decode(packet(payload), options={'ralcwi_model_path': str(path)})
    assert not pcm.any() and '利用不可' in broken.last_reason
    good = VoicePlayback()
    assert len(good.decode(packet(payload))[0]) == 0
    assert len(good.decode(packet(payload, 1))[0]) == 640


def test_settings_default_and_live_toggle_require_real_booleans(tmp_path):
    path = tmp_path/'audio.json'
    settings = AudioSettings(path, tmp_path)
    assert settings.poll(0)['ralcwi_decode'] is True
    path.write_text(json.dumps({'ralcwi_decode': False, 'ralcwi_model_path': 'custom.npz'}))
    assert settings.poll(1)['ralcwi_decode'] is False
    path.write_text(json.dumps({'ralcwi_decode': 'true'}))
    assert settings.poll(2)['ralcwi_decode'] is False
    assert settings.values['ralcwi_model_path'] == 'custom.npz'


@pytest.mark.parametrize('enabled', [True, False])
@pytest.mark.parametrize('hardware_input', [False, True])
def test_audio_service_routes_real_ipc_packets_without_hardware(payload, monkeypatch, enabled, hardware_input):
    import std_t98_multi_audio_service as service
    clock = [100.]
    delivered = deque(packet(payload, i).encode() for i in range(3))
    enqueued, recorded, published = [], [], []
    client = SimpleNamespace(fileno=lambda: 7, try_recv=lambda: delivered.popleft() if delivered else None,
                             close=lambda: None)
    radio_pcm = np.full(3840, 77, np.int16).tobytes()
    radio = SimpleNamespace(take=lambda ch: radio_pcm, poll_monitors=lambda *a: [(42, radio_pcm)])
    class Poller:
        count = 0
        def register(self, *a): pass
        def poll(self, *a):
            self.count += 1
            if self.count == 1: return [(7, service.POLLIN)]
            if self.count == 2:
                clock[0] += .5
                return []
            raise KeyboardInterrupt()
    class Output:
        ai_denoise = False
        render_error = output_error = None
        def __init__(self, *a): pass
        def start(self): pass
        def close(self): pass
        def note_arrival(self, *a): pass
        def note_delivery(self, *a): pass
        def enqueue(self, ch, pcm, **kw): enqueued.append((ch, pcm, kw))
        def snapshot_playing(self): return set()
        def write_health(self): pass
        def set_playback_mode(self, mode): pass
        def set_speaker(self, speaker): pass
    class Settings:
        def __init__(self, *a):
            self.values = {'ralcwi_decode': enabled, 'speaker_agc': False, 'radio_input_frequency': 351287500}
        def poll(self, now): return self.values
    monkeypatch.setattr(service, 'UdsSeqpacketClient', lambda **kw: client)
    monkeypatch.setattr(service, '_connect_secret', lambda *a: (None, None))
    monkeypatch.setattr(service, 'Poller', Poller)
    monkeypatch.setattr(service, 'AudioOutputWorker', Output)
    monkeypatch.setattr(service, 'AudioSettings', Settings)
    monkeypatch.setattr(service, 'StatusPublisher', lambda **kw: SimpleNamespace(
        publish=lambda **kw: published.append(kw), close=lambda: None))
    monkeypatch.setattr(service, 'RecordingWorker', lambda *a: SimpleNamespace(
        submit=lambda *a, **kw: recorded.append((a, kw)), close=lambda: None))
    monkeypatch.setattr(service, 'RadioInputSwitch', lambda: SimpleNamespace(
        error='', update=lambda *a: radio if hardware_input else None, close=lambda: None))
    monkeypatch.setattr(service, 'frequency_matches', lambda *a: True)
    monkeypatch.setattr(service.stall_probe, 'start_status', lambda *a: None)
    monkeypatch.setattr(service.stall_probe, 'ENABLED', False)
    monkeypatch.setattr(service.time, 'time', lambda: clock[0])
    monkeypatch.setattr(service, '_maybe_publish_audio_metrics', lambda *a: 1000.)
    monkeypatch.setattr(VoicePlayback, '_engine', lambda *a: pytest.fail('RALCWI called AMBE'))
    service.main(['--headless'])
    assert len(recorded) == 3
    assert len(enqueued) == (3 if enabled else 5 if hardware_input else 0)
    if enabled:
        assert all(len(pcm) == service.AUDIO_BURST_BYTES and not kw.get('preview', False)
                   for _, pcm, kw in enqueued)
        assert all(row[1]['playback']['decoder']['hardware_evaluation'] == 'on_hold' for row in recorded)
    elif hardware_input:
        assert all(kw.get('preview') is True and pcm == radio_pcm for _, pcm, kw in enqueued)
    assert any('RALCWI' in p.get('payload_dict', {}).get('audio_status', '') for p in published)


def test_muted_loss_timeline_and_live_gap_option(payload):
    d = VoicePlayback()
    a, _ = d.decode(packet(payload, call_stat=1))
    b, _ = d.decode(packet(payload, 1, call_stat=1, missed=2))
    assert len(a)+len(b) == 4*640
    live = VoicePlayback()
    outputs = [live.decode(packet(payload), options={'fill_lost_frames': False})[0],
               live.decode(packet(payload, 1, missed=2), options={'fill_lost_frames': False})[0],
               live.finish_ralcwi()]
    assert sum(map(len, outputs)) == 2*640
