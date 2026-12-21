# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live engine selection shares synthesis with auxiliary analysis."""
from types import SimpleNamespace

import numpy as np
import pytest

from core.analysis import codec_comparison as cc
from core.audio import vocoders
from core.audio.voice_playback import VoicePlayback
from test_phase_default import make_packet, voice_frames, OPTIONS
from vendor.ambe2 import bitio


@pytest.mark.parametrize('name', [entry.id for entry in cc.CODECS if entry.id not in cc._WORKER_MODULES])
def test_live_adapter_matches_comparison_and_keeps_secret_and_soft_fec(name):
    status = next(row for row in cc.codec_status() if row['id'] == name)
    if not status['available']:
        pytest.skip(status['error'])
    clear = voice_frames(1)[0]
    for kind in ('plain', 'soft', 'secret'):
        live = vocoders.LiveVocoder(name)
        reference = cc.create_decoder(name)
        packet = make_packet(0, clear, kind)
        try:
            for index, payload in enumerate(clear):
                raw = packet.payload[9 * index:9 * (index + 1)]
                soft = bytes.fromhex(packet.quality['soft_fec']['blocks'])[9 * index:9 * (index + 1)] if kind == 'soft' else None
                quality = live._quality(raw, soft)
                info = bitio.t49_to_info49(payload)
                expected, _ = reference.decode(live._frame(info, (quality.e0, quality.e1, quality.failure)))
                actual, _ = live.decode_info(payload, raw, soft) if kind == 'secret' else live.decode_raw(raw, soft)
                np.testing.assert_array_equal(actual, expected)
            assert live.missing(4).shape == (640,)
        finally:
            live.close()
            reference.close()


def test_engine_change_releases_previous_state_and_failed_choice_is_visible(monkeypatch):
    created = []

    class Engine:
        def __init__(self, name):
            if name == 'broken':
                raise RuntimeError('missing model')
            self.name, self.closed = name, False
            created.append(self)

        def close(self): self.closed = True

    monkeypatch.setattr(vocoders, 'LiveVocoder', Engine)
    playback = VoicePlayback()
    first = playback._engine({'playback_engine': 'first'})
    assert playback._engine({'playback_engine': 'first'}) is first
    second = playback._engine({'playback_engine': 'second'})
    assert first.closed and second.name == 'second'
    assert playback._engine({'playback_engine': 'broken'}) is None
    assert second.closed and playback.vocoder_error == 'missing model'
    playback.close()


def test_neural_channels_own_workers_and_do_not_reset_other_channels(monkeypatch):
    workers = []

    class Worker:
        def __init__(self):
            self.reset_count = 0
            self.closed = False
            self.info = {}
            workers.append(self)

        def reset(self): self.reset_count += 1
        def close(self): self.closed = True

    monkeypatch.setattr('core.audio.worker_guard.check_worker_memory', lambda *args: None)
    module = SimpleNamespace(Worker=Worker, shared_worker=lambda: pytest.fail('shared state'))
    first = cc._NeuralDecoder(module=module, isolated=True)
    second = cc._NeuralDecoder(module=module, isolated=True)
    assert first.worker is not second.worker
    assert [worker.reset_count for worker in workers] == [1, 1]
    first.close()
    assert workers[0].closed and not workers[1].closed
    second.close()


def test_catalog_includes_future_analysis_entry_without_a_second_ui_list(monkeypatch):
    extra = cc.Codec('future-vocoder', 'Future', 'new model')
    monkeypatch.setattr(cc, 'CODECS', (*cc.CODECS, extra))
    monkeypatch.setattr(cc, 'BY_ID', {**cc.BY_ID, extra.id: extra})
    monkeypatch.setattr(cc, 'codec_status', lambda: [dict(id=extra.id, available=True, label=extra.label)])
    assert extra.id in vocoders.engine_ids()
    assert any(row['id'] == extra.id for row in vocoders.catalog()['ambe'])


def test_selected_engine_runs_through_live_voice_gates():
    playback = VoicePlayback()
    try:
        packet = make_packet(0, voice_frames(1)[0])
        pcm, _ = playback.decode(packet, options={**OPTIONS, 'playback_engine': 'independent-c'})
        assert pcm.shape == (640,) and np.any(pcm)
        assert playback.engine.name == 'independent-c'
        # Unknown encrypted identity still stays silent even with another engine.
        playback.secret = None
        packet = make_packet(1, voice_frames(1)[0], 'secret')
        pcm, _ = playback.decode(packet, options={**OPTIONS, 'playback_engine': 'independent-c'})
        assert not np.any(pcm)
    finally:
        playback.close()


@pytest.mark.parametrize('choice, explicit, expected', [
    ('neural_v6', None, {'ralcwi_ai': True}),
    ('neural_v5b', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5b'}),
    ('neural_v5c', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5c'}),
    ('neural_v5d', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5d'}),
    ('neural_v5e', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5e'}),
    ('neural_v5f', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5f'}),
    ('neural_v5g', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5g'}),
    ('neural_v5h', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5h'}),
    ('neural_v5i', None, {'ralcwi_ai': True, 'ralcwi_ai_variant': 'v5i'}),
    ('codebook_slots', None, {'ralcwi_ai': False, 'ralcwi_slot_rules': True}),
    ('neural_v6', False, {'ralcwi_ai': False}),
])
def test_ralcwi_live_selection_preserves_explicit_comparison_options(monkeypatch, choice, explicit, expected):
    from test_ralcwi_native import packet
    seen = []

    def create(options):
        seen.append(options)
        raise ValueError('stop before synthesis')

    decoder = VoicePlayback()
    monkeypatch.setattr(decoder, '_new_ralcwi', create)
    options = {'ralcwi_playback_engine': choice, 'speaker_agc': False}
    if explicit is not None:
        options['ralcwi_ai'] = explicit
    decoder.decode(packet(bytes(36)), options=options)
    assert len(seen) == 1
    assert all(seen[0].get(key) == value for key, value in expected.items())
