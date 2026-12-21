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

import pytest

import std_t98_multi_audio_service as service
from core.audio.recordings import AudioSettings
from test_native_controller import make_controller


class FakeSd:
    """Two outputs; hostapi 0 is WASAPI."""

    def query_devices(self):
        return [dict(name='Speakers', max_output_channels=2, hostapi=0),
                dict(name='USB Speaker', max_output_channels=2, hostapi=0)]

    def query_hostapis(self, index):
        return dict(name='WASAPI')


def test_live_speaker_is_saved_and_reaches_the_audio_service(tmp_path):
    from core.ui.audio_settings import AudioSettingsFile
    from core.ui.controller import Preferences
    root = Path(__file__).resolve().parents[1]
    audio = AudioSettingsFile(root, Preferences(memory=True), path=tmp_path / 'audio_settings.json')
    controller = make_controller(tmp_path, mock=True, audio=audio)
    assert json.loads(controller.status_bytes[5:])['audio']['speaker_device'] == ''
    controller._apply(dict(action='audio_speaker', value='USB Speaker|WASAPI'))
    assert json.loads(controller.status_bytes[5:])['audio']['speaker_device'] == 'USB Speaker|WASAPI'
    assert json.loads((tmp_path / 'audio_settings.json').read_text(encoding='utf-8'))['speaker_device'] == 'USB Speaker|WASAPI'
    assert AudioSettings(tmp_path / 'audio_settings.json', tmp_path).poll(0)['speaker_device'] == 'USB Speaker|WASAPI'
    for bad in (None, 5, 'x' * 513):
        with pytest.raises(ValueError):
            controller._apply(dict(action='audio_speaker', value=bad))


def test_audio_service_switches_output_device_and_falls_back(monkeypatch):
    monkeypatch.setattr(service, 'sd', FakeSd())
    output = service.AudioOutputWorker(None, None, True, 1)
    output.set_speaker('USB Speaker|WASAPI')
    assert output.device == 1 and output._reopen_stream and output.speaker_error == ''
    output._reopen_stream = False
    output.set_speaker('USB Speaker|WASAPI')                  # unchanged: nothing to reopen
    assert not output._reopen_stream
    output.set_speaker('Gone|WASAPI')                         # not connected: default output, error kept
    assert output.device is None and output._reopen_stream and 'Gone' in output.speaker_error
    output._reopen_stream = False
    output._speaker_retry_at = 0                              # replugged: found again on the next poll
    monkeypatch.setattr(service, 'resolve_output', lambda sd, key: 0)
    output.set_speaker('Gone|WASAPI')
    assert output.device == 0 and output.speaker_error == '' and output._reopen_stream
    output.set_speaker('')
    assert output.device is None


def test_every_library_player_uses_the_saved_speaker_and_follows_changes(tmp_path, monkeypatch):
    import key_tool
    sd = FakeSd()
    monkeypatch.setattr(key_tool, 'CONFIG_PATH', str(tmp_path / 'key_tool_config.json'))
    monkeypatch.setattr(key_tool, 'DATA_DIR', str(tmp_path))
    assert key_tool.library_speaker_index(sd, '') is None
    assert key_tool.library_speaker_index(sd, 'USB Speaker|WASAPI') == 1
    assert key_tool.library_speaker_index(sd, 'Gone|WASAPI') is None
    monkeypatch.setitem(__import__('sys').modules, 'sounddevice', sd)
    early = key_tool.SeekPlayer()                      # e.g. the 比較 windows build their own players
    assert early.available and early.device is None
    key_tool.set_library_speaker('USB Speaker|WASAPI')
    assert early.device == 1                           # an open player switches at once
    assert json.loads((tmp_path / 'key_tool_config.json').read_text(encoding='utf-8'))['library_speaker'] == 'USB Speaker|WASAPI'
    assert key_tool.SeekPlayer().device == 1           # a new one starts on the saved speaker
    key_tool.set_library_speaker('')
    assert early.device is None


def test_status_bar_lists_playing_channels_with_their_level(tmp_path):
    controller = make_controller(tmp_path, mock=True)
    controller.state = 'running'
    cells = [SimpleNamespace(playing=(index in (1, 3)), receiving=(index in (1, 3))) for index, _ in enumerate(controller.channels)]
    levels = {controller.channels[1].slot: 23.4, controller.channels[3].slot: float('nan')}
    controller.channel_levels = SimpleNamespace(levels=lambda spectrum, columns: levels)
    controller._playing_tick(SimpleNamespace(cells=cells), {'seq': 1}, 10.0)
    shown = json.loads(controller.status_bytes[5:])['playing_levels']
    assert [item['db'] for item in shown] == [23, None] and all(item['label'] for item in shown)
    assert not any(item['replay'] for item in shown)
    cells[1].playing = cells[3].playing = False                   # silence: the bar clears (after the 0.4 s spacing)
    controller._playing_tick(SimpleNamespace(cells=cells), {'seq': 2}, 10.1)
    assert json.loads(controller.status_bytes[5:])['playing_levels'] == shown
    controller._playing_tick(SimpleNamespace(cells=cells), {'seq': 3}, 10.6)
    assert json.loads(controller.status_bytes[5:])['playing_levels'] == []
    controller.state = 'stopped'
    controller._publish_status()
    assert json.loads(controller.status_bytes[5:])['playing_levels'] == []


def test_perf_cause_tells_pc_load_from_radio_conditions():
    from app import perf_monitor as pm
    item = lambda level: pm.Item(level, '')
    snap = lambda quality, rf=pm.OK, audio=pm.OK, load=pm.OK: SimpleNamespace(
        quality=item(quality), rf=item(rf), audio=item(audio), load=item(load))
    assert pm.PerfMonitor.cause(snap(pm.BAD)) == ('radio', '電波')                 # quality down, no sign of load
    assert pm.PerfMonitor.cause(snap(pm.WARN, load=pm.WARN)) == ('pc', 'PC負荷')   # quality down and the machine is busy
    assert pm.PerfMonitor.cause(snap(pm.BAD, rf=pm.BAD))[0] == 'pc'
    assert pm.PerfMonitor.cause(snap(pm.OK, audio=pm.WARN))[0] == 'pc_margin'      # quality kept, little headroom
    assert pm.PerfMonitor.cause(snap(pm.OK)) == ('ok', '異常なし')
    assert pm.PerfMonitor.cause(snap(pm.NONE))[0] == 'none'
    assert pm.PerfMonitor.cause(SimpleNamespace(quality=None))[0] == 'none'


def test_status_bar_shows_the_calls_own_level_when_played_after_it_ended(tmp_path):
    controller = make_controller(tmp_path, mock=True)
    controller.state = 'running'
    slot = controller.channels[1].slot
    live = {'level': 20.0}
    controller.channel_levels = SimpleNamespace(levels=lambda spectrum, columns: {slot: live['level']})

    def tick(now, receiving, playing):
        cells = [SimpleNamespace(playing=False, receiving=False) for _ in controller.channels]
        cells[1] = SimpleNamespace(playing=playing, receiving=receiving)
        controller._playing_tick(SimpleNamespace(cells=cells), {'seq': now}, now)
        return json.loads(controller.status_bytes[5:])['playing_levels']

    tick(1.0, receiving=True, playing=False)          # the call is received at 20 dB, then at 10 dB
    live['level'] = 10.0
    tick(2.0, receiving=True, playing=False)
    live['level'] = 0.0                               # call over: the channel is quiet again
    shown = tick(3.0, receiving=False, playing=True)  # sequential playback of that call
    assert shown == [dict(label=shown[0]['label'], replay=True, db=15)]
    live['level'] = 12.0
    shown = tick(4.0, receiving=True, playing=True)   # played while received: the live level
    assert shown[0]['replay'] is False and shown[0]['db'] == 12
