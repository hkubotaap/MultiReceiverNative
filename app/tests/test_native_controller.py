# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Controller lifecycle and wire compatibility without RF/audio hardware."""
import json
from pathlib import Path
import socket
import struct
import threading
import time

import numpy as np
import pytest

from core.ui.controller import Controller, ControllerServer, Preferences, encode_snapshot, packet, receive
from core.ui.replay import Cell, Channel, DisplayDetails, Frame, Trace, write_trace

ROOT = Path(__file__).resolve().parents[1]


def make_controller(tmp_path, **kwargs):
    from core.ui.sleep_prevention import SleepInhibitor
    kwargs.setdefault('sleep_inhibitor', SleepInhibitor(supported=False))
    return Controller(ROOT, preferences=Preferences(memory=True), profile_directory=tmp_path, **kwargs)


def test_snapshot_matches_trace(tmp_path):
    channels = (Channel(1, 2, 'S1', 351250000.),)
    frame = Frame(1.25, (Cell(True, True, 2, True, 92., 3, 4, 'ABCD', DisplayDetails('Voice', 'Playing', 'key=00000', '秘話', .3)),), np.linspace(-110, -30, 16))
    path = tmp_path / 'snapshot.t98ui'
    write_trace(path, channels, [frame], 351250000., 800000., bins=16, version=3)
    assert encode_snapshot(channels, frame, 351250000., 800000.) == path.read_bytes()
    assert Trace(path).frame(0).cells == frame.cells


@pytest.mark.parametrize('action,value', [('gain', float('nan')), ('gain', True), ('gain', -1), ('gain', 114), ('squelch', -101), ('squelch', 1), ('band', 'missing'), ('profile', 'missing')])
def test_reject_invalid_controls(tmp_path, action, value):
    c = make_controller(tmp_path, mock=True)
    before = c.gain, c.squelch, c.band, c.profile
    with pytest.raises(ValueError):
        c._apply(dict(action=action, value=value))
    assert (c.gain, c.squelch, c.band, c.profile) == before
    assert c.supervisor is None


def test_mock_lifecycle_and_no_hardware(tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail('Mock opened hardware')
    c = make_controller(tmp_path, mock=True, factory=forbidden, holder_check=forbidden)
    assert c.state == 'stopped' and not c.has_data
    c._apply(dict(action='gain', value=42., auto=False))
    c._apply(dict(action='squelch', value=-63.))
    c._apply(dict(action='start'))
    assert not c.has_data
    c._poll()
    assert c.has_data and c.state == 'running'
    target = tmp_path / 'mock.t98ui'
    target.write_bytes(c.snapshot_bytes[5:])
    assert len(Trace(target).frame(0).cells) == 97
    with pytest.raises(ValueError):
        c._apply(dict(action='profile', value=''))   # the band may change while receiving; the profile may not
    with pytest.raises(ValueError):
        c._apply(dict(action='start'))
    c._apply(dict(action='stop'))
    c._apply(dict(action='stop'))
    assert c.state == 'stopped' and not c.has_data
    assert c.preferences.get('gain/tuner_db') == 42.
    c._apply(dict(action='start'))
    c._poll()
    target.write_bytes(c.snapshot_bytes[5:])
    assert Trace(target).frame(0).seconds == 0
    c._apply(dict(action='shutdown'))
    assert c.closed.is_set()
    c._stop()


class FakeSupervisor:
    def __init__(self, *args, **kwargs):
        self.options = kwargs
        self.calls = []
        self.exit_message = ''
        self.aggregator = None
    def start(self):
        self.calls.append('start')
    def stop(self):
        self.calls.append('stop')
    def poll(self, timeout):
        pass
    def set_gain(self, *args):
        self.calls.append(('gain', args))
        return True
    def set_squelch(self, *args):
        self.calls.append(('squelch', args))
        return True


def test_real_adapter_uses_own_supervisor_and_initial_controls(tmp_path, monkeypatch):
    instances = []
    def factory(*args, **kwargs):
        instances.append(FakeSupervisor(*args, **kwargs))
        return instances[-1]
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=factory, holder_check=lambda: [])
    assert not instances  # Merely opening the controller never opens SDR.
    c._apply(dict(action='gain', value=42., auto=False, hardware_agc=False))
    c._apply(dict(action='squelch', value=-63.))
    c._apply(dict(action='start'))
    own = instances[0]
    assert '--manual-gain' in own.options['backend_args'] and '--no-agc' in own.options['backend_args']
    c._poll()
    assert ('gain', (False, 42., False)) in own.calls
    assert ('squelch', (-63.,)) in own.calls
    assert not c.has_data
    own.exit_message = 'RF service exited'
    c._poll()
    assert c.state == 'stopped' and c.error == own.exit_message and own.calls.count('stop') == 1


def test_other_receiver_blocks_start_without_stopping_it(tmp_path):
    c = make_controller(tmp_path, factory=lambda *a, **kw: pytest.fail('opened SDR'), holder_check=lambda: [object()])
    with pytest.raises(RuntimeError):
        c._apply(dict(action='start'))
    c._stop()
    assert c.state == 'stopped' and c.supervisor is None


def test_failed_start_cleanup_on_owner_thread(tmp_path):
    own = FakeSupervisor()
    def fail():
        raise RuntimeError('test startup failed')
    own.start = fail
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    worker = threading.Thread(target=c.run)
    worker.start()
    try:
        c.enqueue(dict(action='start'))
        deadline = time.monotonic()+3
        while not c.error and time.monotonic()<deadline:
            time.sleep(.01)
        assert c.state == 'stopped' and 'test startup failed' in c.error
        assert own.calls == ['stop']
    finally:
        c.closed.set()
        worker.join(3)
    assert not worker.is_alive()


def test_profile_update_preserves_comments(tmp_path):
    path = tmp_path / 'test.toml'
    path.write_text('# keep comment\n[sdr]\ndriver="rtlsdr"\ntuner_gain=30.0\n[demod]\nsquelch_threshold=-50.0\n', encoding='utf-8')
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='profile', value=str(path)))
    c._apply(dict(action='gain', value=39., auto=False, hardware_agc=False))
    c._apply(dict(action='squelch', value=-64.))
    assert '# keep comment' in path.read_text()
    c._configure()
    assert (c.gain, c.squelch, c.auto_gain, c.hardware_agc) == (39., -64., False, False)


def test_framing_survives_timeout_mid_packet():
    left, right = socket.socketpair()
    stop = threading.Event()
    right.settimeout(.02)
    wire = packet(1, b'{"action":"status"}')
    def send():
        left.sendall(wire[:2]);time.sleep(.08);left.sendall(wire[2:8]);time.sleep(.08);left.sendall(wire[8:])
    sender = threading.Thread(target=send)
    sender.start()
    try:
        assert receive(right, stop) == (1, b'{"action":"status"}')
    finally:
        sender.join();left.close();right.close()


def test_hackrf_profile_preserves_gain_stages(tmp_path):
    path = tmp_path / 'hackrf.toml'
    path.write_text('[sdr]\ndriver="hackrf"\nlna_gain=40\nvga_gain=20\namp=true\nauto_gain=false\n', encoding='utf-8')
    own = FakeSupervisor()
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, 'options', kw) or own, holder_check=lambda: [])
    c._apply(dict(action='profile', value=str(path)))
    assert c.gain == 71.
    c._apply(dict(action='start'))
    args = own.options['backend_args']
    assert args[args.index('--lna-gain')+1] == '40'
    assert args[args.index('--vga-gain')+1] == '20'
    assert '--amp' in args
    assert c._retry['gain'][3] == c.config.sdr.resolved_hackrf_gains()
    c._stop()


def test_server_auth_commands_and_shutdown(tmp_path):
    c = make_controller(tmp_path, mock=True)
    server = ControllerServer(c)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        with socket.create_connection(('127.0.0.1', server.port), timeout=2) as bad:
            bad.sendall(packet(1, b'{"token":"wrong"}'))
            assert bad.recv(1) == b''
        assert c.state == 'stopped'
        with socket.create_connection(('127.0.0.1', server.port), timeout=3) as client:
            client.sendall(packet(1, json.dumps(dict(token=c.token)).encode()))
            kind, data = receive(client)
            assert kind == 1 and json.loads(data)['state'] == 'stopped'
            assert receive(client)[0] == 2
            client.sendall(packet(1, b'{"action":"start"}'))
            deadline = time.monotonic()+3
            while time.monotonic()<deadline:
                kind, data = receive(client)
                if kind == 1 and json.loads(data).get('has_data'):
                    break
            else:
                pytest.fail('No running mock status')
            client.sendall(packet(1, b'{"action":"shutdown"}'))
            client.shutdown(socket.SHUT_WR)
            while client.recv(65536):
                pass
        thread.join(4)
        assert not thread.is_alive() and c.state == 'stopped'
    finally:
        c.closed.set();thread.join(4)


@pytest.mark.parametrize('size', [0, 2*1024*1024+1])
def test_reject_packet_size(size):
    left, right = socket.socketpair()
    try:
        left.sendall(struct.pack('<I', size))
        with pytest.raises(ValueError):
            receive(right)
    finally:
        left.close();right.close()


@pytest.mark.parametrize('action,value', [('volume', -1), ('volume', 201), ('volume', 50.5), ('volume', True),
                                          ('voice_output', 1), ('voice_output', 'false')])
def test_reject_invalid_audio_controls(tmp_path, action, value):
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(dict(action=action, value=value))
    assert c.audio.values == {}


def test_live_audio_controls_write_shared_settings_file(tmp_path):
    from core.ui.audio_settings import AudioSettingsFile
    path = tmp_path / 'audio_settings.json'
    path.write_text(json.dumps(dict(volume=0.8, exclude_frequencies=[351200000])), encoding='utf-8')
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=path)
    c = make_controller(tmp_path, mock=True, audio=audio)
    assert json.loads(c.status_bytes[5:])['volume'] == 80
    c._apply(dict(action='volume', value=150))
    c._apply(dict(action='voice_output', value=False))
    stored = json.loads(audio.path.read_text(encoding='utf-8'))
    # Keys the window does not own (channel roles) are kept.
    assert stored == dict(volume=1.5, exclude_frequencies=[351200000], voice_output=False)
    status = json.loads(c.status_bytes[5:])
    assert status['volume'] == 150 and status['voice_output'] is False


def test_memory_preferences_never_write_user_audio_settings(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='volume', value=10))
    assert c.audio.memory and c.audio.volume == 10


def test_real_start_passes_audio_settings_and_reports_processes(tmp_path, monkeypatch):
    from core.pipeline.multi_stack_dashboard import ProcessView
    from core.ui.audio_settings import AudioSettingsFile
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=tmp_path / 'audio_settings.json')
    own = FakeSupervisor()
    own.mode_label = 'full-stack'
    own.process_views = [ProcessView('backend', 'py', 'rf.py', 11, 'STARTING'), ProcessView('audio', 'py', 'a.py', 12, 'RUNNING')]
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, 'options', kw) or own, holder_check=lambda: [], audio=audio)
    c._apply(dict(action='start'))
    assert own.options['audio_args'] == audio.service_args()
    assert '--audio-settings' in own.options['audio_args'] and '--record-dir' in own.options['audio_args']
    assert audio.values['frequencies']  # the raster the audio service maps roles onto
    status = json.loads(c.status_bytes[5:])
    assert [(p['label'], p['tone'], p['text']) for p in status['processes']] == [('RF', 'starting', '起動中…'), ('音声', 'running', '')]
    assert status['processes'][0]['detail'] == '最初の報告待ち（SDRを開いている途中など）'
    assert status['message'] == 'Running (full-stack).'
    own.process_views[0].state = 'STALLED'
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert status['processes'][0]['text'] == '応答なし' and status['message'].startswith('RF受信処理から応答がありません')
    own.process_views[0].state = 'RUNNING'
    c._poll()
    assert json.loads(c.status_bytes[5:])['message'] == 'Running (full-stack).'
    c._stop()
    status = json.loads(c.status_bytes[5:])
    assert status['processes'] == [] and status['message'] == 'Stopped.'


def test_mock_start_shows_process_chips_without_hardware(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='start'))
    status = json.loads(c.status_bytes[5:])
    assert [p['label'] for p in status['processes']] == ['RF', 'プロトコル', '音声']
    assert status['message'] == 'Running (mock).'
    c._stop()


def test_channel_roles_follow_audio_service_mapping(tmp_path):
    from core.audio.recordings import channel_frequencies
    from core.ui.audio_settings import AudioSettingsFile
    path = tmp_path / 'audio_settings.json'
    path.write_text(json.dumps(dict(volume=1.0, solo_frequencies=[1])), encoding='utf-8')
    c = make_controller(tmp_path, mock=True, audio=AudioSettingsFile(ROOT, Preferences(memory=True), path=path))
    raster = channel_frequencies(['--band', c.band])
    # The audio service keys roles by channel id == snapshot slot.
    assert {str(slot) for slot in c.slot_frequency} == set(raster)
    first, second = c.channels[0].slot, c.channels[1].slot
    c._apply(dict(action='role', role='solo', slots=[first, second], enabled=True))
    c._apply(dict(action='role', role='exclude', slots=[second], enabled=True))
    stored = json.loads(path.read_text(encoding='utf-8'))
    assert stored['solo_frequencies'] == sorted([1, raster[str(first)]])  # unknown entries are kept
    assert stored['excluded_frequencies'] == [raster[str(second)]]
    status = json.loads(c.status_bytes[5:])
    assert status['roles']['solo'] == [first] and status['roles']['exclude'] == [second]
    assert [a[0] for a in status['role_menu']] == ['exclude', 'mute', 'solo', 'priority', 'notify']
    # Enabling a role a channel already has does not clear its other roles (as Qt).
    c._apply(dict(action='role', role='notify', slots=[first], enabled=True))
    c._apply(dict(action='role', role='notify', slots=[first], enabled=True))
    assert json.loads(c.status_bytes[5:])['roles']['notify'] == [first]
    c._apply(dict(action='clear_role', role='solo'))
    assert json.loads(path.read_text(encoding='utf-8'))['solo_frequencies'] == []


@pytest.mark.parametrize('request_', [dict(role='loud', slots=[1], enabled=True), dict(role='solo', slots=[], enabled=True),
                                      dict(role='solo', slots=[99999], enabled=True), dict(role='solo', slots=[True], enabled=True),
                                      dict(role='solo', slots=[1], enabled=1)])
def test_reject_invalid_roles(tmp_path, request_):
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(dict(action='role', **request_))
    assert c.audio.values == {}


def test_view_preferences_use_qt_keys(tmp_path):
    c = make_controller(tmp_path, mock=True)
    assert json.loads(c.status_bytes[5:])['view'] == dict(detail_cards_open=False, cards_view='list', card_zoom=1.0)
    c._apply(dict(action='view', name='detail_cards_open', value=True))
    c._apply(dict(action='view', name='cards_view', value='tiles'))
    assert c.preferences.get('detail_cards_open') is True and c.preferences.get('cards_view') == 'tiles'
    assert json.loads(c.status_bytes[5:])['view'] == dict(detail_cards_open=True, cards_view='tiles', card_zoom=1.0)
    c.preferences.set('detail_cards_open', 'true')   # as QSettings stores it in the registry
    assert c._view_preferences()['detail_cards_open'] is True
    for bad in (dict(name='cards_view', value='grid'), dict(name='detail_cards_open', value=1), dict(name='geometry', value='x')):
        with pytest.raises(ValueError):
            c._apply(dict(action='view', **bad))


class BandSupervisor(FakeSupervisor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.backend_args = tuple(kwargs.get('backend_args', ()))
        self.rf_mode, self.services_only, self.mode_label = 'local', False, 'full-stack'
    def set_band(self, center, count, args):
        self.calls.append(('band', center, count))
        self.backend_args = tuple(args)
        return True


def band_controller(tmp_path, monkeypatch, instances):
    from core.ui.audio_settings import AudioSettingsFile
    def factory(*args, **kwargs):
        instances.append(BandSupervisor(*args, **kwargs))
        return instances[-1]
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=factory, holder_check=lambda: [],
                        audio=AudioSettingsFile(ROOT, Preferences(memory=True), path=tmp_path / 'audio_settings.json'))
    c._apply(dict(action='band', value='351'))
    c._apply(dict(action='start'))
    return c


def test_band_change_while_receiving_retunes_live(tmp_path, monkeypatch):
    from core.audio.recordings import channel_frequencies
    instances = []
    c = band_controller(tmp_path, monkeypatch, instances)
    c._apply(dict(action='band', value='467'))
    own = instances[0]
    assert len(instances) == 1 and c.state == 'running'          # no restart
    assert own.calls[-1][0] == 'band' and own.backend_args[-2:] == ('--band', '467')
    assert c.audio.values['frequencies'] == channel_frequencies(['--band', '467'])   # audio follows the raster
    status = json.loads(c.status_bytes[5:])
    assert status['band'] == '467' and status['message'].startswith('受信帯域を切り替えました')
    assert c.preferences.get('band') == '467'


def test_band_change_needing_new_geometry_reopens_stack(tmp_path, monkeypatch):
    instances = []
    c = band_controller(tmp_path, monkeypatch, instances)
    c._apply(dict(action='band', value='468'))
    assert len(instances) == 2 and instances[0].calls[-1] == 'stop' and c.state == 'running'
    assert instances[1].options['backend_args'][1] == '468' and c.supervisor is instances[1]
    with pytest.raises(ValueError):
        c._apply(dict(action='profile', value=''))   # the profile still needs a stop, as in Qt
    c._stop()


def test_patrol_requires_two_bands_and_rotates_live_bands(tmp_path, monkeypatch):
    instances = []
    c = band_controller(tmp_path, monkeypatch, instances)
    with pytest.raises(ValueError):
        c._apply(dict(action='patrol', value=True))
    for name, value in (('patrol/bands', '351,467,468'), ('patrol/dwell_sec', 0), ('patrol/hold', 'false')):
        c.preferences.set(name, value)
    c._apply(dict(action='patrol', value=True))
    assert json.loads(c.status_bytes[5:])['patrol'] is True
    c._poll()
    assert c.band == '467' and json.loads(c.status_bytes[5:])['message'].startswith('巡回: ')
    c._poll()   # 468 needs a restart: skipped for this session, stays on 467
    assert c.band == '467' and '468' in c.patrol.skipped and '巡回から外しました' in c.message
    c._poll()
    assert c.band == '351' and len(instances) == 1
    c._apply(dict(action='patrol', value=False))
    assert c.message.startswith('帯域の巡回を止めました')
    c._stop()


def test_patrol_holds_during_calls(tmp_path, monkeypatch):
    instances = []
    c = band_controller(tmp_path, monkeypatch, instances)
    for name, value in (('patrol/bands', '351,467'), ('patrol/dwell_sec', 0), ('patrol/hold', 'true'), ('patrol/hang_sec', 5)):
        c.preferences.set(name, value)
    c._apply(dict(action='patrol', value=True))
    c._receiving = True
    c._patrol_tick(time.monotonic())
    assert c.band == '351'
    c._stop()


class TunerSupervisor(FakeSupervisor):
    def set_auto_gain_options(self, *args):
        self.calls.append(('auto_gain_options', args))
        return True
    def set_call_channels(self, *args):
        self.calls.append(('call_channels', args))
        return True
    def set_freq_auto(self, *args):
        self.calls.append(('freq_auto', args))
        return True


def tuner_profile(tmp_path):
    path = tmp_path / 'tuner.toml'
    path.write_text('# unit\n[sdr]\ndriver="rtlsdr"\ncenter_freq=351200000.0\n[demod]\nsquelch_threshold=-50.0\n', encoding='utf-8')
    return path


def test_antenna_bias_tee_and_calibration_write_the_profile(tmp_path):
    from app.profile_store import DEFAULT_ANTENNA_TEXT, read_freq_err_offset, read_sdr_settings
    path = tuner_profile(tmp_path)
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(dict(action='antenna', value='RX'))   # per-unit values need a profile
    c._apply(dict(action='profile', value=str(path)))
    tuner = json.loads(c.status_bytes[5:])['tuner']
    assert tuner['antenna'] == DEFAULT_ANTENNA_TEXT and tuner['antennas'] == [DEFAULT_ANTENNA_TEXT, 'RX']
    c._apply(dict(action='antenna', value=' Custom '))
    c._apply(dict(action='bias_tee', value=True))
    c._apply(dict(action='freq_err', value='-1460'))
    c._apply(dict(action='freq_auto', value=True))
    settings = read_sdr_settings(path)
    assert (settings['antenna'], settings['bias_tee'], settings['freq_auto']) == ('Custom', True, True)
    assert read_freq_err_offset(path) == -1460 and '# unit' in path.read_text()
    tuner = json.loads(c.status_bytes[5:])['tuner']
    assert tuner['antennas'][-1] == 'Custom' and tuner['bias_tee'] and tuner['freq_err'] == '-1460' and tuner['freq_auto']
    c._apply(dict(action='antenna', value=DEFAULT_ANTENNA_TEXT))
    c._apply(dict(action='bias_tee', value=False))
    c._apply(dict(action='freq_err', value=''))
    settings = read_sdr_settings(path)
    assert 'antenna' not in settings and 'bias_tee' not in settings and read_freq_err_offset(path) is None
    c._apply(dict(action='start'))
    with pytest.raises(ValueError):
        c._apply(dict(action='antenna', value='RX'))   # the SDR is open: next start only
    c._stop()


@pytest.mark.parametrize('request_', [dict(action='freq_err', value='abc'), dict(action='freq_err', value='nan'),
                                      dict(action='freq_err', value=3), dict(action='bias_tee', value=1),
                                      dict(action='auto_gain_options', call_hold=True, gain_max=101),
                                      dict(action='auto_gain_options', call_hold=1, gain_max=0),
                                      dict(action='demod', weak_demod=True), dict(action='apply_estimate')])
def test_reject_invalid_tuner_controls(tmp_path, request_):
    path = tuner_profile(tmp_path)
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='profile', value=str(path)))
    before = path.read_text()
    with pytest.raises(ValueError):
        c._apply(request_)
    assert path.read_text() == before


def test_options_reach_backend_args_and_go_live(tmp_path, monkeypatch):
    from core.ui.audio_settings import AudioSettingsFile
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=tmp_path / 'audio_settings.json')
    own = TunerSupervisor()
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, 'options', kw) or own, holder_check=lambda: [], audio=audio)
    c._apply(dict(action='auto_gain_options', call_hold=True, gain_max=38))
    c._apply(dict(action='demod', weak_demod=True, dual_demod=True))
    assert c.preferences.values == {**c.preferences.values, 'gain/call_hold': True, 'gain/max_db': 38,
                                    'demod/weak': True, 'demod/dual': True}
    slot = next(iter(c.slot_frequency))
    c._apply(dict(action='role', role='mute', slots=[slot], enabled=True))
    c._apply(dict(action='start'))
    args = own.options['backend_args']
    assert '--auto-gain-call-hold' in args and args[args.index('--auto-gain-max') + 1] == '38'
    assert args[args.index('--auto-gain-call-ignore') + 1] == str(c.slot_frequency[slot])
    assert {'--c-chanbank', '--weak-demod', '--dual-demod'} <= set(args)
    c._apply(dict(action='auto_gain_options', call_hold=False, gain_max=0))
    c._apply(dict(action='clear_role', role='mute'))
    assert ('auto_gain_options', (False, 0.)) in own.calls and ('call_channels', ([], False)) in own.calls
    c._apply(dict(action='demod', weak_demod=False, dual_demod=True))
    assert json.loads(c.status_bytes[5:])['message'] == '弱い局向けの復調は、受信を停止して開始し直すと切り替わります。'
    c._stop()


def test_freq_estimate_is_shown_applied_and_auto_value_saved(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.profile_store import read_freq_err_offset
    path = tuner_profile(tmp_path)
    own = TunerSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None)
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='profile', value=str(path)))
    c._apply(dict(action='start'))
    assert json.loads(c.status_bytes[5:])['tuner']['estimate'] == '推定ずれ: 受信中の交信から測定します'
    own.aggregator.freq_error = dict(estimate_hz=-1400.4, channels=4, samples=12, spread_hz=35., suggested_hz=1460.,
                                     auto=True, applied_hz=1450., corrections=2)
    c._poll()
    tuner = json.loads(c.status_bytes[5:])['tuner']
    assert tuner['estimate'] == ('推定ずれ -1400 Hz（4ch・12回・ch間の幅 35 Hz）→ 補正値 +1460 Hz\n'
                                 '自動補正中: 適用 +1450 Hz・補正 2 回') and tuner['can_apply_estimate']
    c._apply(dict(action='freq_auto', value=False))
    assert ('freq_auto', (False,)) in own.calls
    c._apply(dict(action='apply_estimate'))
    assert read_freq_err_offset(path) == 1460
    c._stop()   # the last automatic correction is kept for the next start
    assert read_freq_err_offset(path) == 1450 and c.freq_err == 1450
    assert json.loads(c.status_bytes[5:])['message'] == '自動補正の値 +1450 Hz をプロファイルに保存しました。'


def test_audio_window_options_write_the_shared_file(tmp_path):
    from core.audio.recordings import AudioSettings
    from core.ui.audio_settings import AudioSettingsFile
    path = tmp_path / 'audio_settings.json'
    path.write_text(json.dumps(dict(crc_min_percent=70, volume=0.5)), encoding='utf-8')
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=path)
    c = make_controller(tmp_path, mock=True, audio=audio)
    status = json.loads(c.status_bytes[5:])
    assert status['audio']['fields']['playback_quality_min_percent'] == 70   # the older key is still read
    assert [row[0] for row in status['audio_schema']['checks']][:2] == ['voice_output', 'speaker_agc']
    c._apply(dict(action='audio_check', name='recording', value=False))
    c._apply(dict(action='audio_field', name='playback_quality_min_percent', value=50))
    c._apply(dict(action='audio_field', name='min_recording_seconds', value=2.54))
    c._apply(dict(action='notify', notify_csms='200100002 200100002, x', notify_user_codes='12 a 34', notify_sound=False))
    stored = json.loads(path.read_text(encoding='utf-8'))
    assert 'crc_min_percent' not in stored and stored['playback_quality_min_percent'] == 50 and stored['volume'] == .5
    assert stored['min_recording_seconds'] == 2.5 and stored['recording'] is False and stored['notify_sound'] is False
    status = json.loads(c.status_bytes[5:])['audio']
    assert status['enabled']['record_frame_bits'] is False and status['checks']['recording'] is False
    assert (status['notify_csms'], status['notify_user_codes']) == ('200100002, x', '12, 34')   # as the Qt fields show them
    # The audio service reads what the native window wrote.
    assert AudioSettings(path, repo_root=ROOT).poll(0)['playback_quality_min_percent'] == 50


def test_listening_adjustments_reach_the_audio_service_file(tmp_path):
    from core.audio.listening_enhance import agc_params
    from core.audio.recordings import AudioSettings
    from core.ui.audio_settings import AudioSettingsFile
    path = tmp_path / 'audio_settings.json'
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=path)
    c = make_controller(tmp_path, mock=True, audio=audio)
    status = json.loads(c.status_bytes[5:])['audio']
    assert status['fields']['listen_low_cut_hz'] == 0 and status['fields']['listen_high_cut_hz'] == 4000
    assert status['listen']['agc_speed'] == 'normal' and status['listen']['off_at_maximum'] == ['listen_high_cut_hz']
    for name, value in (('agc_target_db', -12), ('listen_gain_db', 8), ('listen_low_cut_hz', 410), ('listen_noise_percent', 40)):
        c._apply(dict(action='audio_field', name=name, value=value))
    c._apply(dict(action='audio_choice', name='agc_speed', value='fast'))
    with pytest.raises(ValueError):
        c._apply(dict(action='audio_choice', name='agc_speed', value='warp'))
    with pytest.raises(ValueError):
        c._apply(dict(action='audio_field', name='listen_gain_db', value=99))
    values = AudioSettings(path, repo_root=ROOT).poll(0)
    assert (values['agc_target_db'], values['listen_gain_db'], values['listen_low_cut_hz'], values['agc_speed']) == (-12, 8, 410, 'fast')
    assert agc_params(values)['release'] == .4
    c._apply(dict(action='audio_listen_reset'))
    stored = json.loads(path.read_text(encoding='utf-8'))
    assert 'listen_low_cut_hz' not in stored and 'listen_noise_percent' not in stored
    assert stored['listen_gain_db'] == 8 and stored['agc_target_db'] == -12   # only the tone group goes back
    assert json.loads(c.status_bytes[5:])['audio']['fields']['listen_low_cut_hz'] == 0


def test_audio_channel_table_roles_by_frequency(tmp_path):
    c = make_controller(tmp_path, mock=True)
    rows = json.loads(c.status_bytes[5:])['audio']['channels']
    assert len(rows) == 97 and rows[0]['label'].endswith('MHz')
    frequencies = [rows[0]['frequency'], rows[1]['frequency']]
    c._apply(dict(action='role_frequencies', role='solo', frequencies=frequencies, enabled=True))
    c._apply(dict(action='role_frequencies', role='exclude', frequencies=[frequencies[0]], enabled=True))
    audio = json.loads(c.status_bytes[5:])['audio']
    assert audio['roles']['solo'] == [frequencies[1]] and audio['roles']['exclude'] == [frequencies[0]]   # conflicts cleared
    assert audio['summary'] == '除外 1  ·  ソロ 1'
    outside = 999_000_000
    c._apply(dict(action='role_frequencies', role='notify', frequencies=[outside], enabled=True))
    assert json.loads(c.status_bytes[5:])['audio']['channels'][-1]['label'].endswith('（現在の受信範囲外）')
    c._apply(dict(action='clear_all_roles'))
    assert json.loads(c.status_bytes[5:])['audio']['summary'] == '設定なし'


@pytest.mark.parametrize('request_', [dict(action='audio_check', name='missing', value=True),
                                      dict(action='audio_check', name='recording', value=1),
                                      dict(action='audio_field', name='max_recordings', value=98),
                                      dict(action='audio_field', name='volume', value=1),
                                      dict(action='notify'), dict(action='notify', notify_csms=5),
                                      dict(action='role_frequencies', role='solo', frequencies=[True], enabled=True),
                                      dict(action='data_dir', value=''), dict(action='key_tool', frame_anatomy='yes')])
def test_reject_invalid_audio_window_requests(tmp_path, request_):
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(request_)
    assert c.audio.values == {}


def test_data_dir_and_key_tool(tmp_path, monkeypatch):
    c = make_controller(tmp_path, mock=True)
    target = tmp_path / 'records'
    c._apply(dict(action='data_dir', value=str(target)))
    assert c.audio.data_dir == target and c.preferences.values['record_dir_mode'] == 'absolute'
    assert json.loads(c.status_bytes[5:])['audio']['data_dir_path'] == str(target)
    launched = []
    monkeypatch.setattr('subprocess.Popen', lambda *a, **kw: launched.append((a, kw)))
    c._apply(dict(action='key_tool'))
    assert not launched and '模擬モード' in c.message   # a demo never opens the user's recordings
    c.mock = False
    c._apply(dict(action='key_tool', frame_anatomy=True))
    (args,), options = launched[0]
    assert args[1].endswith('key_tool.py') and args[2] == '--frame-anatomy'
    assert options['env']['STD_T98_DATA_DIR'] == str(target)


def test_call_start_and_health_notices(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.pipeline.multi_stack_dashboard import ProcessView
    own = TunerSupervisor()
    own.mode_label = 'full-stack'
    own.process_views = [ProcessView('backend', 'py', 'rf.py', 11, 'RUNNING')]
    view = SimpleNamespace(rx_status='CLOSE', csm=None, sacch={}, audio_status='', crc_percent=None, secret_key=None,
                           secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={3: view}, spectrum=None)
    clock = [1000.]
    monkeypatch.setattr('core.ui.controller.time.monotonic', lambda: clock[0])
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='notify', notify_csms='200100002'))
    c._apply(dict(action='usage', enabled=False))   # its 未登録 notice is tested separately
    c._apply(dict(action='start'))
    view.rx_status, view.csm, view.sacch = 'OPEN', '200100002', {'UserCode': 12, 'CallStat': 1}
    c._poll()
    notices = json.loads(c.status_bytes[5:])['notices']
    assert [(n['slot'], n['desktop'], n['sound']) for n in notices] == [(3, True, True)]
    assert notices[0]['title'].startswith('通話開始  CH03  ') and notices[0]['body'] == 'CSM 200100002  ·  UC 12  ·  秘話  ·  一致: CSM'
    clock[0] += 1
    c._poll()   # the same call is notified once
    assert len(json.loads(c.status_bytes[5:])['notices']) == 1
    own.process_views[0].state = 'STALLED'
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert status['notices'][-1]['title'] == 'RF受信が止まっています' and status['message'].startswith('RF受信処理から応答がありません')
    own.exit_message = 'RF service exited'
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert status['notices'][-1]['title'] == '受信が停止しました' and status['state'] == 'stopped'
    assert [n['id'] for n in status['notices']] == [1, 2, 3]


def test_notice_settings_test_notice_and_queue_limit(tmp_path):
    from core.ui.controller import NOTICE_KEEP
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_desktop=False))
    for _ in range(NOTICE_KEEP + 3):
        c._apply(dict(action='test_notification'))
    notices = json.loads(c.status_bytes[5:])['notices']
    assert len(notices) == NOTICE_KEEP and notices[-1]['id'] == NOTICE_KEEP + 3
    assert notices[-1]['title'] == 'テスト通知' and notices[-1]['desktop'] is False and notices[-1]['sound'] is True


@pytest.mark.parametrize('kind', ['information', 'default', 'warning', 'error', 'question'])
def test_notification_sound_choice_persists_and_is_attached_to_notices(tmp_path, kind):
    from core.ui.audio_settings import AudioSettingsFile
    path = tmp_path / 'audio_settings.json'
    audio = AudioSettingsFile(ROOT, Preferences(memory=True), path=path)
    c = make_controller(tmp_path, mock=True, audio=audio)
    assert json.loads(c.status_bytes[5:])['audio']['notify_sound_kind'] == 'information'
    c._apply(dict(action='notify', notify_sound_kind=kind))
    c._apply(dict(action='test_notification'))
    status = json.loads(c.status_bytes[5:])
    assert status['audio']['notify_sound_kind'] == kind
    assert status['notices'][-1]['sound_kind'] == kind and status['notices'][-1]['sound_file'] == ''
    restored = AudioSettingsFile(ROOT, Preferences(memory=True), path=path)
    assert restored.values['notify_sound_kind'] == kind
    c._apply(dict(action='notify', notify_sound_kind='warning', notify_sound=False))
    c._apply(dict(action='test_notification'))
    notices = json.loads(c.status_bytes[5:])['notices']
    assert notices[-2]['sound_kind'] == kind  # pending notices keep their original selection
    assert notices[-1]['sound_kind'] == 'warning' and notices[-1]['sound'] is False


def test_custom_notification_sound_accepts_a_local_pcm_wav(tmp_path):
    import wave
    sound = tmp_path / '通知音.wav'
    with wave.open(str(sound), 'wb') as output:
        output.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        output.writeframes(b'\0\0' * 800)
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_sound_kind='custom', notify_sound_file=str(sound)))
    c._apply(dict(action='test_notification'))
    status = json.loads(c.status_bytes[5:])
    assert status['audio']['notify_sound_file'] == str(sound.resolve())
    assert status['notices'][-1]['sound_kind'] == 'custom'
    assert status['notices'][-1]['sound_file'] == str(sound.resolve())
    c._apply(dict(action='notify', notify_sound_kind='default'))
    c._apply(dict(action='notify', notify_sound_kind='custom'))
    assert c.audio.values['notify_sound_file'] == str(sound.resolve())


@pytest.mark.parametrize('invalid', ['missing', 'corrupt', 'empty', 'wrong_extension'])
def test_invalid_notification_wav_does_not_replace_settings(tmp_path, invalid):
    import wave
    sound = tmp_path / ('sound.mp3' if invalid == 'wrong_extension' else 'sound.wav')
    if invalid == 'corrupt':
        sound.write_bytes(b'not a WAV')
    elif invalid in ('empty', 'wrong_extension'):
        with wave.open(str(sound), 'wb') as output:
            output.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            output.writeframes(b'' if invalid == 'empty' else b'\0\0' * 800)
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_sound_kind='question'))
    before = dict(c.audio.values)
    with pytest.raises(ValueError):
        c._apply(dict(action='notify', notify_desktop=False, notify_sound_kind='custom', notify_sound_file=str(sound)))
    assert c.audio.values == before


@pytest.mark.parametrize('changes', [dict(notify_sound_kind='unknown'), dict(notify_sound_kind=[]),
                                     dict(notify_sound_file=3), dict(notify_sound_kind='custom'),
                                     dict(notify_sound_file='bad\0path')])
def test_invalid_notification_sound_choices_are_rejected(tmp_path, changes):
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(dict(action='notify', **changes))
    assert c.audio.values == {}


def test_malformed_saved_notification_sound_falls_back_to_original_sound(tmp_path):
    c = make_controller(tmp_path, mock=True)
    for kind, filename in (([], 3), ('custom', ''), ('unknown', None)):
        c.audio.update(notify_sound_kind=kind, notify_sound_file=filename)
        c._apply(dict(action='test_notification'))
        status = json.loads(c.status_bytes[5:])
        assert status['audio']['notify_sound_kind'] == status['notices'][-1]['sound_kind'] == 'information'
        assert status['notices'][-1]['sound_file'] == ''


def test_mock_demo_calls_raise_frequency_notices(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='role_frequencies', role='notify', frequencies=list(c.slot_frequency.values()), enabled=True))
    c._apply(dict(action='start'))
    for _ in range(400):
        c._poll()
    notices = [n for n in json.loads(c.status_bytes[5:])['notices'] if n['title'].startswith('通話開始')]
    assert notices and all('一致: 周波数' in n['body'] for n in notices)
    c._stop()


def test_perf_monitor_off_by_default_then_measures(tmp_path, monkeypatch):
    c = make_controller(tmp_path, mock=True)
    assert json.loads(c.status_bytes[5:])['perf'] == {**json.loads(c.status_bytes[5:])['perf'], 'enabled': False, 'notify': True}
    c._apply(dict(action='start'))
    c._poll()
    assert 'rf' not in json.loads(c.status_bytes[5:])['perf']   # off: nothing is measured
    sampled = []
    monkeypatch.setattr(c.perf.sampler, 'sample', lambda roles=None: sampled.append(roles) or {'total': 12.0, 'controller': 3.0})
    c._apply(dict(action='window', pid=4321))
    c._apply(dict(action='perf', enabled=True))
    c._poll()
    perf = json.loads(c.status_bytes[5:])['perf']
    assert perf['enabled'] and perf['cpu']['value'] == '12%' and perf['rf']['value'] == '測定中'
    assert perf['history'] and perf['history'][-1][2] == 12.0
    assert perf['cpu']['detail'].endswith('プロセス別（1コア=100%）: 管理 3%')
    assert sampled[-1]['gui'] == 4321 and 'controller' in sampled[-1]
    c._stop()
    assert 'rf' not in json.loads(c.status_bytes[5:])['perf']


def test_perf_breakdown_needs_timing_at_start_and_alerts(tmp_path, monkeypatch):
    from app import perf_monitor as pm
    monkeypatch.setenv('STD_T98_TIMING', '0')
    own = TunerSupervisor()
    own.process_pids = {'backend': 11}
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='perf', enabled=True, notify=True))
    c._apply(dict(action='start'))
    import os
    assert os.environ['STD_T98_TIMING'] == '1' and json.loads(c.status_bytes[5:])['perf']['measuring']
    bad = pm.Snapshot(pm.Item(pm.BAD, '90.0%'), pm.Item(pm.OK, '音切れ 0'), pm.Item(pm.OK, '10%'), pm.Item(pm.OK, '0.00秒'), .9, 10.)
    monkeypatch.setattr(c.perf, 'update', lambda *a, **kw: bad)
    clock = [5000.]
    monkeypatch.setattr('core.ui.controller.time.monotonic', lambda: clock[0])
    for _ in range(12):
        clock[0] += 1.
        c._poll()
    assert json.loads(c.status_bytes[5:])['notices'][-1]['title'] == '処理落ちしています'
    with pytest.raises(ValueError):
        c._apply(dict(action='perf'))
    with pytest.raises(ValueError):
        c._apply(dict(action='window', pid=True))
    c._stop()


def test_usage_monitor_logs_calls_while_receiving(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.usage_monitor import read_call_log, call_log_path
    own = TunerSupervisor()
    view = SimpleNamespace(rx_status='CLOSE', csm=None, sacch={}, audio_status='', crc_percent=None, secret_key=None,
                           secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view}, spectrum=None, dqpsk={})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    folder = c.usage.log_dir()
    assert str(folder).startswith(c._usage_folder.name)   # tests never touch the user's std98_data
    c._apply(dict(action='usage', notify=True, cooldown=0))
    c._apply(dict(action='start'))
    view.rx_status, view.csm, view.crc_percent = 'OPEN', '201240001', 99.
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert status['usage']['live'] == 1 and status['usage']['counts'] == {'UNREGISTERED': 1}
    assert status['notices'][-1]['title'].startswith('利用監視: 未登録')
    c._stop()   # the call still on the air is ended and logged
    calls = read_call_log(call_log_path(folder, __import__('time').time()))
    assert [(call.csm, call.channel_label) for call in calls] == [('201240001', 'CH 05')]
    assert json.loads(c.status_bytes[5:])['usage']['live'] == 0
    with pytest.raises(ValueError):
        c._apply(dict(action='usage', cooldown=241))
    c._apply(dict(action='usage', enabled=False))
    assert c.preferences.values['usage_monitor_enabled'] is False and json.loads(c.status_bytes[5:])['usage']['counts'] == {}


def test_usage_window_rows_filter_play_and_reset(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = TunerSupervisor()
    view = SimpleNamespace(rx_status='OPEN', csm='201240001', sacch={}, audio_status='', crc_percent=99., secret_key=None,
                           secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view}, spectrum=None, dqpsk={})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    c._poll()
    assert 'live_calls' not in json.loads(c.status_bytes[5:])['usage']   # nothing listed while the window is closed
    c._apply(dict(action='usage_view', open=True, filter='all'))
    usage = json.loads(c.status_bytes[5:])['usage']
    assert [(r['ch'], r['csm'], r['verdict_label'], r['alert']) for r in usage['live_calls']] == [('CH 05', '201240001', '未登録', True)]
    clock = [__import__('time').monotonic() + 10]
    monkeypatch.setattr('core.ui.controller.time.monotonic', lambda: clock[0])
    monkeypatch.setattr('app.usage_monitor.CALL_END_GAP_SEC', -1)   # the next poll ends the call
    view.rx_status = 'CLOSE'
    c._poll()
    usage = json.loads(c.status_bytes[5:])['usage']
    assert not usage['live_calls'] and usage['history'][0]['csm'] == '201240001' and usage['history_total'] == 1
    c._apply(dict(action='usage_view', open=True, filter='OK'))
    assert json.loads(c.status_bytes[5:])['usage']['history'] == []
    c._apply(dict(action='usage_view', open=True, filter='alerts'))
    row = json.loads(c.status_bytes[5:])['usage']['history'][0]
    launched = []
    monkeypatch.setattr('app.usage_monitor.find_recording', lambda folder, call: tmp_path / 'call.t98raw')
    monkeypatch.setattr('core.audio.tool_instance.send_open', lambda folder, path: False)
    monkeypatch.setattr('subprocess.Popen', lambda *a, **kw: launched.append(a[0]))
    c._apply(dict(action='usage_play', id=row['id']))
    assert launched[0][-2:] == ['--open', str(tmp_path / 'call.t98raw')]
    with pytest.raises(ValueError):
        c._apply(dict(action='usage_play', id=123))
    with pytest.raises(ValueError):
        c._apply(dict(action='usage_view', open=True, filter='bogus'))
    c._apply(dict(action='usage_reset'))
    assert json.loads(c.status_bytes[5:])['usage']['history'] == []
    c._apply(dict(action='usage_view', open=False))
    assert 'history' not in json.loads(c.status_bytes[5:])['usage']
    c._stop()


def test_congestion_tab_rows_and_strips(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='start'))
    for _ in range(60):
        c._poll()
    c._apply(dict(action='usage_view', open=True, tab='congestion', range=1440, sort='average', active_only=True))
    congestion = json.loads(c.status_bytes[5:])['usage']['congestion']
    assert 'history' not in json.loads(c.status_bytes[5:])['usage']   # only the visible tab's data is sent
    assert len(congestion['edges']) == 181 and congestion['edges'][-1] == 1440
    rows = congestion['rows']
    assert rows and all(len(row['minutes']) == 180 for row in rows) and rows[0]['minutes'][0] == -1   # not watched
    assert [row['average'] for row in rows] == sorted((row['average'] for row in rows), reverse=True)
    assert congestion['onair'] >= 0 and congestion['calls'] >= 0
    c._apply(dict(action='usage_view', open=True, tab='congestion', range=15, sort='channel', active_only=False))
    congestion = json.loads(c.status_bytes[5:])['usage']['congestion']
    assert len(congestion['rows']) == 97 and len(congestion['rows'][0]['minutes']) == 15
    for bad in (dict(range=30), dict(sort='x'), dict(tab='x'), dict(active_only=1), dict(range=True)):
        with pytest.raises(ValueError):
            c._apply({'action': 'usage_view', 'open': True, 'tab': 'congestion', **bad})
    c._stop()


def test_permit_rules_tab_load_save_and_external_edit(tmp_path, monkeypatch):
    from app.usage_monitor import load_rules
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='usage_view', open=True, tab='rules'))
    rules = json.loads(c.status_bytes[5:])['usage']['rules']
    assert rules['rows'] == [] and '未作成' in rules['status']['text']
    version = rules['version']
    rows = [['201240001', '384', '', '3R15', 'OFF', '貸出A', None], ['', '', '', '', '', '', None],
            ['200100002', '', '12345', '', 'ON', '', '2026-10-01']]
    c._apply(dict(action='usage_rules_save', rows=rows))
    rules = json.loads(c.status_bytes[5:])['usage']['rules']
    assert rules['version'] == version + 1 and not rules['status']['error'] and '2件を保存' in rules['status']['text']
    today = __import__('time').strftime('%Y-%m-%d')
    assert rules['rows'][0][:6] == ['201240001', '384', '', '3R15', 'OFF', '貸出A'] and rules['rows'][0][6] == today
    assert rules['rows'][1][6] == '2026-10-01' and rules['info']['201240001'][1] == 0
    saved, errors = load_rules(c.usage.rules_path())
    assert not errors and [rule.csm for rule in saved] == ['201240001', '200100002']
    # A bad row: nothing is saved and the message names the row.
    c._apply(dict(action='usage_rules_save', rows=[['201240001', '999', '', '', '', '', None]]))
    rules = json.loads(c.status_bytes[5:])['usage']['rules']
    assert rules['status']['error'] and rules['status']['text'].startswith('保存していません。\n1行目') and len(rules['rows']) == 2
    assert rules['saves'] == 2   # every answered save counts, so the window knows a refusal arrived
    for bad in (None, [['a']], [[1, '', '', '', '', '', None]]):
        with pytest.raises(ValueError):
            c._apply(dict(action='usage_rules_save', rows=bad))
    # Another tool saves the file: the next poll picks it up.
    c.usage.rules_path().write_text('csm,uc,key,ch,secret,note\n201240001,,,,,\n', encoding='utf-8')
    c.usage.rules_checked = 0.
    c._apply(dict(action='start'))
    c._poll()
    rules = json.loads(c.status_bytes[5:])['usage']['rules']
    assert len(rules['rows']) == 1 and rules['status']['text'].endswith('別のツールでの変更を反映しました')
    c._apply(dict(action='usage_rules_reload'))
    assert json.loads(c.status_bytes[5:])['usage']['rules']['version'] > rules['version']
    c._stop()


def test_quality_and_sync_tabs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = TunerSupervisor()
    view = SimpleNamespace(rx_status='OPEN', csm='201240001', sacch={'UserCode': 384}, audio_status='', crc_percent=98.,
                           secret_key=None, secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view}, spectrum=None, dqpsk={})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    c._poll()
    c._stop()   # the call is logged to the day log the quality tab reads
    c._apply(dict(action='usage_view', open=True, tab='quality', days=1, metric='crc'))
    quality = json.loads(c.status_bytes[5:])['usage']['quality']
    assert quality['total'] == 1 and quality['selected'] == '201240001' and quality['rows'][0][0] == '201240001'
    assert quality['rows'][0][9] == 98 and quality['chart']['points'][0][2] == 98.0
    assert quality['chart']['title'].startswith('CSM 201240001 · 1交信')
    c._apply(dict(action='usage_view', open=True, tab='quality', days=1, search='nothing-matches'))
    quality = json.loads(c.status_bytes[5:])['usage']['quality']
    assert quality['rows'] == [] and quality['selected'] is None and quality['chart']['points'] == []
    c._apply(dict(action='usage_view', open=True, tab='quality', days=1, group='ch'))
    assert json.loads(c.status_bytes[5:])['usage']['quality']['rows'][0][0] == 'CH 05'
    c._apply(dict(action='usage_view', open=True, tab='sync', sync_days=7))
    sync = json.loads(c.status_bytes[5:])['usage']['sync']
    assert sync['summary'].startswith('まだ記録がありません') and sync['kinds'][0] == 'CSM取得'
    for bad in (dict(days=2), dict(group='x'), dict(metric='x'), dict(min_calls=-1), dict(search=5), dict(selected=3),
                dict(shared_axis='yes')):
        with pytest.raises(ValueError):
            c._apply({'action': 'usage_view', 'open': True, 'tab': 'quality', **bad})


def test_usage_report_period_summary_and_export(tmp_path, monkeypatch):
    import datetime
    from types import SimpleNamespace
    own = TunerSupervisor()
    view = SimpleNamespace(rx_status='OPEN', csm='201240001', sacch={}, audio_status='', crc_percent=99., secret_key=None,
                           secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view}, spectrum=None, dqpsk={})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    c._poll()
    c._stop()
    c._apply(dict(action='usage_view', open=True, tab='calls'))
    c._apply(dict(action='usage_report', preset='今日'))
    report = json.loads(c.status_bytes[5:])['usage']['report']
    today = datetime.date.today().isoformat()
    assert (report['first'], report['last']) == (today, today) and report['name'] == f'usage_report_{today}'
    assert report['summary'] == f'{today}: 交信 1 件・無線機 1 台・違反／未登録 1 件'
    c._apply(dict(action='usage_report', preset='期間を指定', first='2026-10-02', last='2026-10-01'))
    report = json.loads(c.status_bytes[5:])['usage']['report']
    assert (report['first'], report['last']) == ('2026-10-01', '2026-10-02') and '交信 0 件' in report['summary']
    with pytest.raises(ValueError):
        c._apply(dict(action='usage_report', preset='期間を指定', first='10/01', last='2026-10-02'))
    c._apply(dict(action='usage_report', preset='今日'))
    opened = []
    monkeypatch.setattr('os.startfile', lambda path: opened.append(path), raising=False)
    c._apply(dict(action='usage_report_export', path=str(tmp_path / 'out' / 'report'), format='csv'))
    assert (tmp_path / 'out' / 'report.csv').read_text(encoding='utf-8-sig').startswith('利用監視レポート') or \
        (tmp_path / 'out' / 'report.csv').exists()
    c._apply(dict(action='usage_report_export', path=str(tmp_path / 'r.html'), format='html'))
    assert '201240001' in (tmp_path / 'r.html').read_text(encoding='utf-8') and opened == [str(tmp_path / 'r.html')]
    with pytest.raises(ValueError):
        c._apply(dict(action='usage_report_export', path='', format='html'))
    c._apply(dict(action='usage_report', open=False))
    assert 'report' not in json.loads(c.status_bytes[5:])['usage']


def _cleanup_controller(tmp_path, data):
    c = make_controller(tmp_path / 'ctl', mock=False)
    c.audio.data_dir = data.root
    c.preferences.set('dqpsk/directory', str(data.root / 'dqpsk'))
    c._cleanup_allowed = True   # memory preferences block deleting; this test owns its data folder
    return c


def wait_cleaned(c):
    deadline = time.monotonic() + 5
    while c.cleanup_result is None and time.monotonic() < deadline:
        time.sleep(.01)
    c._cleanup_tick(time.monotonic())


def test_data_cleanup_lists_days_and_moves_selected_kind_to_recycle_bin(tmp_path, recycle_bin):
    from tests_support_cleanup import make_data
    data = make_data(tmp_path / 'data')
    data('2026-10-09', 1)
    data('2026-10-10', 1)
    data.dqpsk('2026-10-09', 1)
    c = _cleanup_controller(tmp_path, data)
    c._apply(dict(action='cleanup_view', open=True))
    cleanup = json.loads(c.status_bytes[5:])['cleanup']
    assert [row['day'] for row in cleanup['rows']] == ['2026-10-10', '2026-10-09']
    assert cleanup['rows'][1]['counts']['recordings'] == 1 and cleanup['rows'][1]['sizes']['dqpsk'] == '1010 B'
    assert cleanup['preview'] == '保存日数・容量の上限が未設定です' and not cleanup['auto']
    c._apply(dict(action='cleanup_delete', items=[['dqpsk', '2026-10-09'], ['wav', '2026-10-10']]))
    wait_cleaned(c)
    cleanup = json.loads(c.status_bytes[5:])['cleanup']
    assert cleanup['message'].endswith('をごみ箱へ移しました') and len(recycle_bin.moved) == 2
    assert cleanup['rows'][0]['bytes']['wav'] == 0 and cleanup['rows'][1]['bytes']['dqpsk'] == 0
    with pytest.raises(ValueError):
        c._apply(dict(action='cleanup_delete', items=[['dqpsk', '2026-10-09']]))   # nothing left there
    for bad in ([['x', '2026-10-09']], [['wav', 5]], 'all'):
        with pytest.raises(ValueError):
            c._apply(dict(action='cleanup_delete', items=bad))


def test_data_cleanup_settings_auto_run_and_demo_guard(tmp_path, recycle_bin):
    from tests_support_cleanup import make_data
    data = make_data(tmp_path / 'data')
    data('2026-10-01', 1)
    data('2026-10-02', 1)
    c = _cleanup_controller(tmp_path, data)
    c._apply(dict(action='cleanup_settings', auto=True, keep_days={'recordings': 1}, cap_gb=2.5, cap={'monitor': True}))
    assert c.preferences.values['cleanup/keep_days/recordings'] == 1 and c.preferences.values['cleanup/cap/monitor'] is True
    c._apply(dict(action='cleanup_view', open=True))
    cleanup = json.loads(c.status_bytes[5:])['cleanup']
    assert cleanup['auto'] and cleanup['cap_gb'] == 2.5 and cleanup['preview'].startswith('今の設定で削除される分: 2 日分')
    c._cleanup_next = 0.   # due now
    c._cleanup_tick(time.monotonic())
    wait_cleaned(c)
    assert '自動削除: ' in c.message and str(c.preferences.values['cleanup/last_run']).endswith('をごみ箱へ移しました')
    assert json.loads(c.status_bytes[5:])['cleanup']['rows'] == []
    for bad in (dict(auto=1), dict(keep_days={'x': 1}), dict(keep_days={'wav': -1}), dict(cap_gb='1'), dict(cap={'wav': True}), {}):
        with pytest.raises(ValueError):
            c._apply(dict(action='cleanup_settings', **bad))
    demo = make_controller(tmp_path / 'demo', mock=True)
    demo.audio.data_dir = data.root
    data('2026-10-03', 1)
    demo._apply(dict(action='cleanup_view', open=True))
    with pytest.raises(ValueError):
        demo._apply(dict(action='cleanup_delete', items=[['recordings', '2026-10-03']]))
    assert not json.loads(demo.status_bytes[5:])['cleanup']['allowed']


def test_gain_monitor_history_and_view(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = TunerSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None, channels={}, spectrum=None, dqpsk={}, gain_state=None)
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    assert json.loads(c.status_bytes[5:])['gain_monitor'] is None   # nothing sent while the window is closed
    for seq, (rms, decision, gain) in enumerate([(-40., 'quiet_wait', 30.), (-10., 'hot', 26.), (-10., 'hot', 26.)], 1):
        own.aggregator.gain_state = dict(seq=seq if seq < 3 else 2, rms_dbfs=rms, clip=0., gain_db=gain, auto=True,
                                         decision=decision, step_db=-4 if decision == 'hot' else 0, squelch_db=-60)
        c._poll()
    c._apply(dict(action='gain_view', open=True))
    gain = json.loads(c.status_bytes[5:])['gain_monitor']
    assert len(gain['points']) == 2   # the repeated report (same seq) is kept once
    # The window words the latest report itself (native_ui/src/gain_texts.cpp) with auto_gain's thresholds.
    assert gain['state']['decision'] == 'hot' and gain['state']['gain_db'] == 26. and gain['state']['squelch_db'] == -60
    assert gain['limits'] == dict(overload=-18., quiet=-36., restore=-24., clip_fraction=.001, quiet_windows=3,
                                  hot_call_windows=2)
    # A non-finite value in an unchecked field does not break the (strict JSON) status.
    own.aggregator.gain_state = dict(seq=9, rms_dbfs=-20., clip=0., gain_db=26., auto=True, restore_to=float('nan'),
                                     squelch_db=float('inf'), step_db=float('nan'))
    c._poll()
    gain = json.loads(c.status_bytes[5:])['gain_monitor']
    assert gain['state']['restore_to'] is None and gain['points'][-1][5:] == [0, None]
    with pytest.raises(ValueError):
        c._apply(dict(action='gain_view', open=1))
    c._stop()
    c._apply(dict(action='start'))
    assert json.loads(c.status_bytes[5:])['gain_monitor']['points'] == []   # a new backend starts afresh
    c._stop()


def test_profile_tools_create_rename_duplicate_delete_assign(tmp_path):
    c = make_controller(tmp_path, mock=True)
    tools = json.loads(c.status_bytes[5:])['profile_tools']
    rtl = next(p for p in tools['presets'] if p['path'].endswith('rtl-sdr.toml'))
    assert tools['device'] == '既定の設定（機器は指定なし）' and not tools['managed'] and tools['preview']['level'] in ('ok', 'warn')
    c._apply(dict(action='profile_create', template=rtl['path'], name='1号機'))
    assert Path(c.profile) == tmp_path / '1号機.toml' and json.loads(c.status_bytes[5:])['profile_tools']['managed']
    with pytest.raises(ValueError, match='既にあります'):
        c._apply(dict(action='profile_create', template=rtl['path'], name='1号機'))
    c._apply(dict(action='profile_create', template=rtl['path'], name='1号機', overwrite=True))
    with pytest.raises(ValueError):
        c._apply(dict(action='profile_create', template=rtl['path'], name='a/b'))
    c._apply(dict(action='profile_rename', name='2号機'))
    assert Path(c.profile).name == '2号機.toml' and not (tmp_path / '1号機.toml').exists()
    c._apply(dict(action='profile_duplicate', name='2号機-コピー'))
    assert Path(c.profile).name == '2号機-コピー.toml' and (tmp_path / '2号機.toml').exists()
    c._apply(dict(action='profile_assign', serial='00000001'))
    tools = json.loads(c.status_bytes[5:])['profile_tools']
    assert tools['serial'] == '00000001' and tools['device'].endswith('シリアル 00000001')
    c._apply(dict(action='profile_assign', serial=None))
    assert json.loads(c.status_bytes[5:])['profile_tools']['serial'] is None
    c._apply(dict(action='profile_delete'))
    assert c.profile == '' and not (tmp_path / '2号機-コピー.toml').exists()
    outside = tmp_path / 'elsewhere' / 'other.toml'
    outside.parent.mkdir()
    outside.write_text('[sdr]\ndriver="rtlsdr"\n', encoding='utf-8')
    c._apply(dict(action='profile_open', path=str(outside)))
    assert c.profile == str(outside) and not json.loads(c.status_bytes[5:])['profile_tools']['managed']
    with pytest.raises(ValueError):
        c._apply(dict(action='profile_rename', name='x'))   # only profiles in the profile folder
    c._apply(dict(action='sdr_detect', purpose='list'))
    assert json.loads(c.status_bytes[5:])['profile_tools']['detect']['error'].startswith('模擬モード')
    c._apply(dict(action='start'))
    with pytest.raises(ValueError):
        c._apply(dict(action='profile_duplicate', name='x'))   # stopped only
    c._stop()


def test_backend_args_are_saved_and_passed_last(tmp_path, monkeypatch):
    own = TunerSupervisor()
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, 'options', kw) or own, holder_check=lambda: [])
    c._apply(dict(action='backend_args', value='  --replay "a b.cf32" '))
    assert c.preferences.values['backend_args'] == '--replay "a b.cf32"'
    assert json.loads(c.status_bytes[5:])['profile_tools']['backend_args'] == '--replay "a b.cf32"'
    with pytest.raises(ValueError):
        c._apply(dict(action='backend_args', value='--replay "unterminated'))
    c._apply(dict(action='start'))
    assert own.options['backend_args'][-2:] == ['--replay', 'a b.cf32']
    c._stop()


def test_sdr_detection_runs_on_a_worker(tmp_path, monkeypatch):
    from app.config_preview import SdrDevice
    c = make_controller(tmp_path, mock=False)
    profile = tmp_path / 'p.toml'
    profile.write_text('[sdr]\ndriver="rtlsdr"\n', encoding='utf-8')
    c._configure()
    c._apply(dict(action='profile_open', path=str(profile)))
    monkeypatch.setattr('app.config_preview.detect_sdrs',
                        lambda timeout=40: ([SdrDevice('rtlsdr', 'Generic RTL2832U', '00000001'), SdrDevice('hackrf', '', 'abc')], ''))
    c._apply(dict(action='sdr_detect', purpose='assign'))
    deadline = time.monotonic() + 5
    while c._sdr_result is None and time.monotonic() < deadline:
        time.sleep(.01)
    c._detect_tick()
    detect = json.loads(c.status_bytes[5:])['profile_tools']['detect']
    assert not detect['running'] and detect['devices'] == [dict(driver='rtlsdr', label='Generic RTL2832U', serial='00000001')]


def test_data_reception_settings_and_start_args(tmp_path, monkeypatch):
    own = TunerSupervisor()
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, 'options', kw) or own, holder_check=lambda: [])
    dqpsk = json.loads(c.status_bytes[5:])['dqpsk']
    assert dqpsk == dict(enabled=False, frequencies='351.200', scan=False, directory='data/dqpsk', save_data=True, save_iq=True)
    c._apply(dict(action='dqpsk_settings', enabled=True, frequencies='351.20625', save_iq=False))
    with pytest.raises(ValueError):
        c._apply(dict(action='dqpsk_settings', frequencies='abc'))
    with pytest.raises(ValueError):
        c._apply(dict(action='dqpsk_settings', scan='yes'))
    c._apply(dict(action='start'))
    args = own.options['backend_args']
    i = args.index('--dqpsk-rtcm')
    assert args[i:i + 6] == ['--dqpsk-rtcm', '--dqpsk-frequencies', '351.20625', '--dqpsk-dir', 'data/dqpsk', '--dqpsk-no-iq']
    with pytest.raises(ValueError):
        c._apply(dict(action='dqpsk_settings', enabled=False))   # on/off only while stopped
    c._stop()
    c._apply(dict(action='dqpsk_settings', frequencies='400.000'))   # outside the 351 MHz band
    starts = len([call for call in own.calls if call == 'start'])
    with pytest.raises(ValueError):
        c._apply(dict(action='start'))
    c._stop()   # the owner loop cleans up a failed start
    assert c.state == 'stopped' and len([call for call in own.calls if call == 'start']) == starts   # no stack opened


def _rf_controller(tmp_path, monkeypatch):
    own = TunerSupervisor()
    own.options = {}
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    def factory(*a, **kw):
        own.options = kw
        return own
    return make_controller(tmp_path, factory=factory, holder_check=lambda: []), own


def test_rf_server_mode_and_correct_iq(tmp_path, monkeypatch):
    c, own = _rf_controller(tmp_path, monkeypatch)
    rf = json.loads(c.status_bytes[5:])['rf']
    assert rf['mode'] == 'local' and rf['correct_iq'] and rf['hint'] == 'このPCの無線機で受信・解析します。'
    c._apply(dict(action='rf_settings', mode='server', token='short'))   # saved as typed, but the start refuses it
    with pytest.raises(ValueError):
        c._apply(dict(action='start'))
    c._stop()
    assert not own.calls
    c._apply(dict(action='rf_settings', mode='server', listen_host='0.0.0.0', token='k' * 16, iq_format='cs8', correct_iq=False))
    with pytest.raises(ValueError):
        c._apply(dict(action='rf_settings', port=0))
    c._apply(dict(action='start'))
    args, options = own.options['backend_args'], own.options
    assert options['rf_mode'] == 'server' and options['rf_token'] == 'k' * 16
    assert args[-8:] == ['--rf-listen', '0.0.0.0', '--rf-port', '9850', '--rf-max-clients', '4', '--rf-iq-format', 'cs8']
    assert '--no-correct-iq' in args and '--c-chanbank' not in args   # an IQ server leaves demodulation to its clients
    own.set_correct_iq = lambda on: own.calls.append(('correct', on)) or True
    c._apply(dict(action='rf_settings', correct_iq=True))   # live
    assert ('correct', True) in own.calls
    with pytest.raises(ValueError):
        c._apply(dict(action='rf_settings', mode='local'))   # the mode only while stopped
    c._stop()


def test_rf_client_probes_the_server_then_starts_on_its_raster(tmp_path, monkeypatch):
    from core.rf.backend_config import BackendConfig, apply_band
    from core.rf.remote_iq import stream_metadata
    c, own = _rf_controller(tmp_path, monkeypatch)
    metadata = stream_metadata(apply_band(BackendConfig(), '467'), 'cs16-scaled-le')
    asked = []
    def fetch(host, port, token):
        asked.append((host, port, token))
        return metadata
    monkeypatch.setattr('core.rf.remote_iq.fetch_metadata', fetch)
    c._apply(dict(action='rf_settings', mode='client', client_host='192.168.1.5', token='k' * 16))
    c._apply(dict(action='start'))
    assert c.state == 'starting' and json.loads(c.status_bytes[5:])['message'].startswith('RFサーバへ接続中')
    deadline = time.monotonic() + 5
    while (c._rf_probe is None or c._rf_probe[1] is None) and time.monotonic() < deadline:
        time.sleep(.01)
    c._rf_tick()
    assert c.state == 'running' and asked == [('192.168.1.5', 9850, 'k' * 16)]
    args = own.options['backend_args']
    assert own.options['rf_mode'] == 'client' and args[args.index('--rf-remote') + 1] == '192.168.1.5'
    assert '--c-chanbank' in args and Path(args[args.index('--config') + 1]).name == 'remote.toml'
    assert c.channels[0].group != 'CH' and c.channels[0].frequency > 460e6   # the server's 467 MHz raster
    c._stop()
    assert c._remote_dir is None and c.channels[0].frequency < 400e6   # back to the profile's raster


def test_rf_client_connection_failure_reports_and_stops(tmp_path, monkeypatch):
    c, own = _rf_controller(tmp_path, monkeypatch)
    monkeypatch.setattr('core.rf.remote_iq.fetch_metadata', lambda *a: (_ for _ in ()).throw(OSError('refused')))
    c._apply(dict(action='rf_settings', mode='client', client_host='10.0.0.9', token='k' * 16))
    c._apply(dict(action='start'))
    deadline = time.monotonic() + 5
    while (c._rf_probe is None or c._rf_probe[1] is None) and time.monotonic() < deadline:
        time.sleep(.01)
    c._rf_tick()
    status = json.loads(c.status_bytes[5:])
    assert status['state'] == 'stopped' and 'refused' in status['error'] and not own.calls


def test_patrol_settings_dialog_values(tmp_path):
    c = make_controller(tmp_path, mock=True)
    patrol = json.loads(c.status_bytes[5:])['patrol_settings']
    assert patrol['bands'] == [] and patrol['dwell_sec'] == 30 and patrol['all_bands'][0][0]
    keys = [key for key, _ in patrol['all_bands']][:2]
    c._apply(dict(action='patrol_settings', bands=keys, dwell_sec=60, hold=False, hang_sec=5, max_stay_sec=0))
    patrol = json.loads(c.status_bytes[5:])['patrol_settings']
    assert patrol['bands'] == keys and patrol['dwell_sec'] == 60 and patrol['hold'] is False
    c._apply(dict(action='patrol', value=True))   # two bands now: on is accepted
    for bad in (dict(bands=keys[:1]), dict(bands=['x', keys[0]]), dict(dwell_sec=5), dict(hang_sec=True), dict(hold=1)):
        with pytest.raises(ValueError):
            c._apply({'action': 'patrol_settings', 'bands': keys, 'dwell_sec': 60, 'hold': True, 'hang_sec': 5,
                      'max_stay_sec': 300, **bad})


def parse_eye_packet(data):
    import struct as st
    assert data[4] == 3
    body = data[5:]
    version, count = st.unpack_from('<BH', body)
    calls = st.unpack_from(f'<{count}H', body, 3)
    offset = 3 + 2 * count
    (eyes,) = st.unpack_from('<H', body, offset)
    offset += 2
    out = []
    for _ in range(eyes):
        index, width, height, opening, spread, offset_hz, span, active = st.unpack_from('<HHHffffB', body, offset)
        offset += 23
        out.append(dict(index=index, w=width, h=height, open=opening, active=active, image=body[offset:offset + width * height]))
        offset += width * height
    assert version == 1 and offset == len(body)
    return calls, out


def test_eye_pattern_mock_relays_eyes_only_while_open(tmp_path):
    c = make_controller(tmp_path, mock=True)
    assert json.loads(c.status_bytes[5:])['eye'] == dict(open=False)
    c._apply(dict(action='start'))
    for _ in range(40):
        c._poll()
    assert c.eye_bytes == b''   # closed: nothing is drawn or sent
    c._apply(dict(action='eye', open=True))
    eye = json.loads(c.status_bytes[5:])['eye']
    assert eye['source'] == 'ok' and len(eye['labels']) == 97 and eye['selection'] == list(range(97))
    assert eye['tile_size'] == 'M' and eye['keep_seconds'] == 300 and eye['only_calls'] is True
    eyes = []
    for _ in range(300):
        c._poll()
        if c.eye_bytes:
            calls, got = parse_eye_packet(c.eye_bytes)
            eyes += got
        if eyes:
            break
        c._mock_eye = (c._mock_eye[0], c._mock_eye[1], 0.)
    assert eyes and eyes[0]['w'] == 96 and eyes[0]['h'] == 64 and len(eyes[0]['image']) == 96 * 64 and eyes[0]['active']
    c._apply(dict(action='eye', selection=[1, 3], tile_size='L', persistence=30, keep_seconds=0))
    eye = json.loads(c.status_bytes[5:])['eye']
    assert eye['selection'] == [1, 3] and eye['tile_size'] == 'L' and eye['persistence'] == 30 and eye['keep_seconds'] == 0
    for bad in (dict(selection=[999]), dict(tile_size='X'), dict(persistence=91), dict(open=1), dict(include_idle='y')):
        with pytest.raises(ValueError):
            c._apply(dict(action='eye', **bad))
    c._apply(dict(action='eye', open=False))
    assert json.loads(c.status_bytes[5:])['eye'] == dict(open=False)


class EyeSupervisor(FakeSupervisor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ready = False
    def set_eye_channels(self, channels, include_idle=False):
        self.calls.append(('eye', tuple(channels), include_idle))
        return self.ready


def test_eye_pattern_tells_backend_channels_and_relays_aggregator_eyes(tmp_path, monkeypatch):
    import numpy as np
    from core.rf.eye_pattern import eye_image_python, eye_payload
    from types import SimpleNamespace
    own = EyeSupervisor()
    rng = np.random.default_rng(1)
    trace = np.convolve(np.repeat(rng.choice((-3., -1., 1., 3.), 480), 26), np.hanning(26) / 13, mode='same')
    payload = eye_payload(eye_image_python(trace, 26), True)['eye']
    own.aggregator = SimpleNamespace(freq_error=None, eye={4: (1, payload)})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='eye', open=True, selection=[4, 5], include_idle=True))
    c._apply(dict(action='start'))
    c._poll()
    assert ('eye', (4, 5), True) in own.calls   # retried until the backend's control link is up
    own.ready = True
    c._poll()
    calls, eyes = parse_eye_packet(c.eye_bytes)
    assert [e['index'] for e in eyes] == [4] and calls == ()
    sequence = c.eye_sequence
    c._poll()
    assert c.eye_sequence == sequence   # nothing new: no packet
    own.calls.clear()
    c._apply(dict(action='eye', open=False))
    assert own.calls == [('eye', (), False)]   # closed: the backend stops drawing


def test_gain_compare_runs_switches_restores_and_offers_rows(tmp_path):
    own = FakeSupervisor()
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='gain', value=30., auto=False, hardware_agc=False))
    status = json.loads(c.status_bytes[5:])['gain_compare']
    assert status['total'] == '5 設定 × 5 分 × 2 周 = 約 50 分' and not status['can_run']
    with pytest.raises(ValueError, match='受信を開始してから'):
        c._apply(dict(action='gain_compare_start'))
    c._apply(dict(action='gain_compare_form', candidates='自動, 40', dwell_min=1, rounds=1))
    assert json.loads(c.status_bytes[5:])['gain_compare']['total'] == '2 設定 × 1 分 × 1 周 = 約 2 分'
    for bad in (dict(dwell_min=0), dict(rounds=11), dict(candidates=5)):
        with pytest.raises(ValueError):
            c._apply(dict(action='gain_compare_form', **bad))
    c._apply(dict(action='start'))
    c._apply(dict(action='gain_compare_start'))
    assert c._retry['gain'] == (True, 0.0, False, None) and c.message.startswith('ゲイン比較: 自動（AGC）・ソフト自動調整')
    with pytest.raises(ValueError, match='比較中'):
        c._apply(dict(action='gain_compare_form', rounds=2))
    start = time.monotonic()
    c._compare_tick(start + 61)
    assert c._retry['gain'] == (False, 40.0, False, None)
    c._compare_tick(start + 125)
    assert c.compare_run is None and c._retry['gain'] == (False, 30.0, False, None)   # back to the user's gain
    deadline = time.time() + 5
    while c._compare_done is None and time.time() < deadline:
        time.sleep(.01)
    c._compare_tick(start + 126)
    view = json.loads(c.status_bytes[5:])['gain_compare']
    assert not view['running'] and len(view['rows']) == 2 and view['rows'][0][0] == '自動（AGC）' and view['rows'][1][8] == '—'
    # The CSV goes to the data folder: a temp folder with memory preferences, never the user's std98_data.
    assert '比較が終わりました。' in view['summary'] and list((Path(c._data_dir()) / 'gain_compare').glob('gain_compare_*.csv'))
    c._apply(dict(action='gain_compare_use', row=1))
    assert c.gain == 40. and c.auto_gain is False
    with pytest.raises(ValueError):
        c._apply(dict(action='gain_compare_use', row=5))


def test_gain_compare_stops_when_reception_stops(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='start'))
    c._apply(dict(action='gain_compare_form', candidates='20, 30', dwell_min=1, rounds=1))
    c._apply(dict(action='gain_compare_start'))
    c._stop()
    c._compare_tick(time.monotonic() + 2)
    assert c.compare_run is None and json.loads(c.status_bytes[5:])['gain_compare']['status'].startswith('受信が止まったため中止しました。')


def test_dqpsk_analysis_view_live_states_and_saved_session(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = FakeSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None, dqpsk={351200000: dict(frequency_hz=351200000, csm='1A2B3', packets=4,
                                                                             crc_failures=1, pich_valid=2, cfo_hz=-12.34,
                                                                             concentration=.5, dropped_samples=0)})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    assert json.loads(c.status_bytes[5:])['dqpsk_view'] == dict(open=False)
    with pytest.raises(ValueError):
        c._apply(dict(action='dqpsk_live'))
    c._apply(dict(action='dqpsk_view', open=True))
    view = json.loads(c.status_bytes[5:])['dqpsk_view']
    assert view['rows'] == [] and view['mode'] == 'ライブ受信：CRC合格データを表示' and not view['saved']
    c._apply(dict(action='start'))
    c._dqpsk_view_tick(time.monotonic() + 5)
    view = json.loads(c.status_bytes[5:])['dqpsk_view']
    assert view['rows'][0]['values'] == ['351.200000', '1A2B3', '4', '1', '2', '-12.3', '0.5000', '0']
    assert '"csm": "1A2B3"' in view['rows'][0]['details']
    session = tmp_path / 'session'
    session.mkdir()
    (session / 'metadata.json').write_text(json.dumps(dict(frequency_hz=351206250, packets=9)), encoding='utf-8')
    events = [dict(event='packet', fields=dict(message_type=1005, epoch_tow_ms=None), sample_offset=n) for n in range(3)]
    (session / 'analysis.jsonl').write_text('\n'.join(json.dumps(e) for e in events) + '\n{"event": "pa', encoding='utf-8')
    c._apply(dict(action='dqpsk_load', path=str(session / 'metadata.json')))
    view = json.loads(c.status_bytes[5:])['dqpsk_view']
    assert view['saved'] and view['mode'] == str(session) and view['rows'][0]['values'][0] == '351.206250'
    assert view['messages'] == [f'RTCM 1005 / TOW None / sample {n}' for n in range(3)]
    c._apply(dict(action='dqpsk_message', index=2))
    assert '"sample_offset": 2' in json.loads(c.status_bytes[5:])['dqpsk_view']['message_details']
    (tmp_path / 'other.json').write_text('{"x": 1}', encoding='utf-8')
    with pytest.raises(ValueError, match='読み込み失敗'):
        c._apply(dict(action='dqpsk_load', path=str(tmp_path / 'other.json')))
    c._apply(dict(action='dqpsk_live'))
    assert json.loads(c.status_bytes[5:])['dqpsk_view']['rows'][0]['values'][1] == '1A2B3'


def test_call_list_permit_add_edit_delete_and_bulk(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.usage_monitor import load_rules
    own = TunerSupervisor()
    view = SimpleNamespace(rx_status='OPEN', csm='201240001', sacch={'UserCode': 384}, audio_status='', crc_percent=99.,
                           secret_key=None, secret_status='', signal_db=None, reception_quality=None)
    other = SimpleNamespace(rx_status='OPEN', csm=None, sacch={}, audio_status='', crc_percent=99., secret_key=None,
                            secret_status='', signal_db=None, reception_quality=None)
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view, 7: other}, spectrum=None, dqpsk={})
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    c._poll()
    c._apply(dict(action='usage_view', open=True, filter='all'))
    usage = json.loads(c.status_bytes[5:])['usage']
    assert usage['permit']['caption'].startswith('PERMIT — 交信を選ぶと') and usage['permit']['add'] is None
    ids = {row['csm']: row['id'] for row in usage['live_calls']}
    c._apply(dict(action='usage_select', ids=[ids['201240001']]))
    permit = json.loads(c.status_bytes[5:])['usage']['permit']
    assert permit['add'] == ['201240001', '384', '', 'CH 05', '', ''] and '（未登録）' in permit['caption']
    # 許可を追加: a bad value stays in the dialog, a good one is saved and re-judges the call.
    c._apply(dict(action='usage_rule_add', cells=['201240001', '999', '', '', '任意', '']))
    answer = json.loads(c.status_bytes[5:])['usage']['permit_status']
    assert answer['error'] and answer['dialog'] == 'add' and answer['saves'] == 1
    c._apply(dict(action='usage_rule_add', cells=['201240001', '12', '', '', '任意', '貸出A']))
    usage = json.loads(c.status_bytes[5:])['usage']
    assert not usage['permit_status']['error'] and usage['permit_status']['text'].startswith('許可を追加しました（CSM 201240001）')
    assert usage['permit']['rows'][0]['cells'] == ['201240001', '12', '', '', '任意', '貸出A']
    assert usage['permit']['rows'][0]['tint'] == 'violation'
    # この交信の値を加える, then 編集 with the merged cells.
    c._apply(dict(action='usage_rule_merge', cells=usage['permit']['rows'][0]['edit']))
    merged = json.loads(c.status_bytes[5:])['usage']['rule_merge']['cells']
    assert merged[1] == '12,384'
    c._apply(dict(action='usage_rule_edit', index=0, cells=merged))
    usage = json.loads(c.status_bytes[5:])['usage']
    assert usage['permit']['rows'][0]['match'] == '一致' and '判定が変わった交信: 適合 1件' in usage['permit_status']['text']
    c._apply(dict(action='usage_rule_delete', index=0))
    assert load_rules(c.usage.rules_path())[0] == []
    with pytest.raises(ValueError):
        c._apply(dict(action='usage_rule_delete', index=0))
    # まとめて許可に追加: the call without a CSM is left out.
    c._apply(dict(action='usage_select', ids=[ids['201240001'], ids['—']]))
    assert json.loads(c.status_bytes[5:])['usage']['permit']['with_csm'] == 1
    c._apply(dict(action='usage_bulk_open'))
    bulk = json.loads(c.status_bytes[5:])['usage']['bulk']
    assert 'CSMが受信できていない交信 1件は対象外です。' in bulk['intro'] and bulk['rows'][0]['default'] == 'add'
    row = bulk['rows'][0]
    assert row['cells']['add'] == ['384', '', 'CH 05', '', ''] and row['existing'] == 'なし'
    c._apply(dict(action='usage_bulk_apply', rows=[dict(action='add', cells=row['cells']['add'])], fields=[True, True, False, True]))
    usage = json.loads(c.status_bytes[5:])['usage']
    assert usage['bulk'] is None and usage['permit_status']['text'].startswith('許可を1件追加しました')
    assert [rule.cells() for rule in load_rules(c.usage.rules_path())[0]] == [('201240001', '384', '', '', '', '')]
    c._apply(dict(action='usage_bulk_open'))
    bulk = json.loads(c.status_bytes[5:])['usage']['bulk']
    assert bulk['rows'][0]['default'] == 'skip' and bulk['rows'][0]['existing'].startswith('既存の許可 1件（全件適合）')
    c._apply(dict(action='usage_bulk_apply', rows=[dict(action='skip', cells=['', '', '', '任意', ''])], fields=[True] * 4))
    answer = json.loads(c.status_bytes[5:])['usage']['permit_status']
    assert answer['error'] and answer['dialog'] == 'bulk' and 'すべて「追加しない」' in answer['text']
    for bad in (dict(rows=[]), dict(rows=[dict(action='x', cells=[''] * 5)], fields=[True] * 4), dict(fields=[1, 1, 1, 1])):
        with pytest.raises(ValueError):
            c._apply({'action': 'usage_bulk_apply', 'rows': [dict(action='add', cells=[''] * 5)], 'fields': [True] * 4, **bad})
    c._apply(dict(action='usage_bulk_close'))
    assert json.loads(c.status_bytes[5:])['usage']['bulk'] is None
    c._stop()


class CaptureSupervisor(TunerSupervisor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.captures = []
    def capture_iq(self, path, seconds):
        self.captures.append((path, seconds))
        self.aggregator.iq_capture = {'state': 'requested', 'path': str(path), 'seconds': seconds}
        return True


def test_iq_trigger_starts_capture_for_matching_user_code(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = CaptureSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None, channels={}, spectrum=None, dqpsk={}, iq_capture=None)
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))
    for bad in (dict(on='yes'), dict(user_codes=5), dict(keep=0), dict(keep=True)):
        with pytest.raises(ValueError):
            c._apply(dict(action='iq_trigger', **bad))
    c._apply(dict(action='iq_trigger', on=True, user_codes='98, x', frequencies='351.2625', keep=3))
    trigger = json.loads(c.status_bytes[5:])['iq_capture']['trigger']
    assert trigger['on'] and trigger['user_codes'] == '98' and trigger['frequencies'] == '351.2625' and trigger['keep'] == 3 and trigger['range'] == [1, 200]
    slot = next(iter(c.slot_frequency))
    c.slot_frequency[slot] = 351_212_500
    from core.pipeline.multi_stack_dashboard import ChannelView
    own.aggregator.channels = {slot: ChannelView(slot, rx_status='OPEN', sacch={'UserCode': 79, 'CallStat': 0})}
    c._poll()
    assert own.captures == []
    own.aggregator.channels = {slot: ChannelView(slot, rx_status='OPEN', sacch={'UserCode': 98, 'CallStat': 0})}
    c._poll()
    (path, seconds), = own.captures
    assert path.parent.name == 'iq_capture' and '_trig_uc98_351.2125MHz' in path.name and seconds == 60.
    c._poll()
    assert len(own.captures) == 1           # one capture per call; nothing while it runs
    # a channel can stand in for its frequency: CH of that slot, no user code
    c._apply(dict(action='iq_trigger', user_codes='', frequencies=f'ch{slot}, 351.2625'))
    assert json.loads(c.status_bytes[5:])['iq_capture']['trigger']['frequencies'] == f'CH{slot:02d}, 351.2625'
    assert c._trigger_settings()[2] == sorted({351_212_500, 351_262_500})
    # the drop-down toggles channels
    c._apply(dict(action='iq_trigger', toggle_channel=slot))
    trigger = json.loads(c.status_bytes[5:])['iq_capture']['trigger']
    assert trigger['selected'] == [] and trigger['frequencies'] == '351.2625'
    assert {item['slot'] for item in trigger['channels']} == set(c.slot_frequency)
    c._apply(dict(action='iq_trigger', toggle_channel=slot))
    assert json.loads(c.status_bytes[5:])['iq_capture']['trigger']['selected'] == [slot]
    with pytest.raises(ValueError):
        c._apply(dict(action='iq_trigger', toggle_channel=9999))


def test_iq_capture_records_and_reports(tmp_path, monkeypatch):
    from types import SimpleNamespace
    own = CaptureSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None, channels={}, spectrum=None, dqpsk={}, iq_capture=None)
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    capture = json.loads(c.status_bytes[5:])['iq_capture']
    assert capture['seconds'] == 60 and not capture['can'] and capture['text'] == '受信中（ローカル受信）に記録できます'
    with pytest.raises(ValueError, match='ローカル受信で受信を開始'):
        c._apply(dict(action='iq_capture'))
    c._apply(dict(action='iq_capture_seconds', value=30))
    for bad in (5, 601, True, '30'):
        with pytest.raises(ValueError):
            c._apply(dict(action='iq_capture_seconds', value=bad))
    c._apply(dict(action='start'))
    capture = json.loads(c.status_bytes[5:])['iq_capture']
    assert capture['can'] and capture['text'].startswith('約 ') and 'kS/s' in capture['text']
    c._apply(dict(action='iq_capture'))
    path, seconds = own.captures[0]
    assert seconds == 30. and path.parent.name == 'iq_capture' and path.suffix == '.cf32'
    assert json.loads(c.status_bytes[5:])['iq_capture']['text'] == '記録を始めています…'
    with pytest.raises(ValueError, match='記録中'):
        c._apply(dict(action='iq_capture'))
    own.aggregator.iq_capture = {'state': 'recording', 'path': str(path), 'seconds': 12.}
    c._poll()
    capture = json.loads(c.status_bytes[5:])['iq_capture']
    assert capture['active'] and capture['text'] == f'記録中… {path.name}（12 秒）'
    own.aggregator.iq_capture = {'state': 'done', 'path': str(path), 'seconds': 30., 'bytes': 192_000_000}
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert not status['iq_capture']['active'] and status['iq_capture']['can']
    assert status['iq_capture']['text'] == f'記録しました: {path.name}（30 秒・192 MB）' and status['message'].startswith('受信信号を記録しました')
    c._stop()


def test_band_manager_supplies_the_bands_and_reloads_a_save(tmp_path):
    """帯域の管理 is edited in native_ui/src/band_editor.cpp; the controller supplies the bands and where to save
    them, and reloads custom_bands.json when the window reports a save."""
    from core.rf import channel_plan as plan
    c = make_controller(tmp_path, mock=True)
    try:
        assert json.loads(c.status_bytes[5:])['band_manager'] == dict(open=False)
        c._apply(dict(action='band_manager', open=True))
        catalog = json.loads(c.status_bytes[5:])['band_manager']
        path = Path(c._data_dir()) / 'custom_bands.json'   # never the user's std98_data with a mock
        assert catalog['open'] and catalog['custom'] == [] and catalog['path'] == str(path)
        assert [b['key'] for b in catalog['builtin']] == [b.key for b in plan.BUILTIN_BANDS]
        first = catalog['builtin'][0]
        assert (first['first_label'], first['last_label'], first['count'], first['center_hz']) == \
            ('3T CH71', '3T CH70', 97, plan.FULL_351_CENTER_HZ)
        assert (first['group'], first['first_number']) == ('3T', 71)
        for bad in (dict(), dict(keys='u1'), dict(keys=[1])):
            with pytest.raises(ValueError):
                c._apply(dict(action='bands_saved', **bad))
        # The window wrote the file: the controller reloads it, the band list and the catalog follow.
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'bands': [dict(key='u1', name='業務 469', first_hz=469_000_000, count=3,
                                                   group='業務', first_number=1, memo='')]}), encoding='utf-8')
        c._apply(dict(action='bands_saved', keys=['u1']))
        assert plan.BANDS_BY_KEY['u1'].count == 3 and plan.BANDS_BY_KEY['u1'].channels[0].label == '業務 CH01'
        status = json.loads(c.status_bytes[5:])
        assert any(b['key'] == 'u1' for b in status['bands'])
        assert status['band_manager']['custom'][0]['name'] == '業務 469'
        # A deleted band in use leaves the selection.
        c._apply(dict(action='band', value='u1'))
        path.write_text(json.dumps({'bands': []}), encoding='utf-8')
        c._apply(dict(action='bands_saved', keys=[]))
        assert 'u1' not in plan.BANDS_BY_KEY and json.loads(c.status_bytes[5:])['band'] == ''
        c._apply(dict(action='band_manager', open=False))
        assert json.loads(c.status_bytes[5:])['band_manager'] == dict(open=False)
    finally:
        plan.reload_bands(tmp_path / 'none.json')   # back to the built-in bands for the other tests


class FakeSoundDevices:
    """sounddevice stand-in: one USB input, the default speaker and a USB output; streams do nothing."""
    CallbackStop = StopIteration

    class default:
        device = (0, 1)

    def __init__(self):
        self.devices = [dict(name='ライン (UA-1G)', hostapi=0, max_input_channels=2, max_output_channels=0, default_samplerate=48000.),
                        dict(name='スピーカー (KH3200V-Q)', hostapi=0, max_input_channels=0, max_output_channels=2, default_samplerate=48000.),
                        dict(name='スピーカー (UA-1G)', hostapi=0, max_input_channels=0, max_output_channels=2, default_samplerate=48000.)]
        self.opened = []

    def query_devices(self, index=None, kind=None):
        if index is None and kind is None:
            return self.devices
        return self.devices[1] if kind == 'output' else self.devices[index]

    def query_hostapis(self, index):
        return dict(name='Windows WASAPI')

    def _stream(self, kind, **kwargs):
        sd = self
        class Stream:
            def start(self):
                sd.opened.append((kind, kwargs.get('device')))
            def stop(self):
                pass
            def abort(self):
                pass
            def close(self):
                sd.opened.append(('closed', kind))
        return Stream()

    def InputStream(self, **kwargs):
        return self._stream('in', **kwargs)

    def OutputStream(self, **kwargs):
        return self._stream('out', **kwargs)


def test_radio_bench_tab_settings_meter_and_test_sound(tmp_path):
    c = make_controller(tmp_path, mock=True)
    sd = c.sound_devices = FakeSoundDevices()
    assert json.loads(c.status_bytes[5:])['radio_bench'] == dict(open=False)
    c._apply(dict(action='radio_bench_view', open=True))
    assert json.loads(c.status_bytes[5:])['radio_bench'] == dict(open=False, loading=True)   # listed on a worker
    deadline = time.time() + 5
    while c._radio_lists is None and time.time() < deadline:
        time.sleep(.01)
    c._radio_tick(time.monotonic())
    bench = json.loads(c.status_bytes[5:])['radio_bench']
    assert [key for _label, key in bench['inputs']][:3] == ['', 'respeaker', 'default']
    assert ['ライン (UA-1G) (Windows WASAPI)', 'ライン (UA-1G)|Windows WASAPI'] in bench['inputs']
    assert bench['outputs'][0] == ['（選んでいません）', ''] and len(bench['outputs']) == 3
    assert bench['input'] == '' and bench['level'] == -20. and bench['frequencies'][0] == ['受信したRALCWIの通話すべて', 0]
    assert len(bench['frequencies']) == 98 and bench['texts']['send_title'].startswith('② 音 → 符号')
    c._apply(dict(action='radio_meter', on=True))
    assert json.loads(c.status_bytes[5:])['radio_bench']['meter_text'] == '入力を選んでください'
    c._apply(dict(action='radio_setting', field='input', value='ライン (UA-1G)|Windows WASAPI'))
    c._apply(dict(action='radio_setting', field='frequency', value=bench['frequencies'][5][1]))
    assert c.audio.values['radio_input'] is True and c.audio.values['radio_input_frequency'] == bench['frequencies'][5][1]
    c._apply(dict(action='radio_meter', on=True))
    assert ('in', 0) in sd.opened and json.loads(c.status_bytes[5:])['radio_bench']['meter']
    c.radio_meter.meter.feed(__import__('numpy').full(480, 16384, dtype='int16'))
    c._radio_tick(time.monotonic() + 1)
    assert json.loads(c.status_bytes[5:])['radio_bench']['meter_text'].startswith('ピーク -6.0 dBFS')
    # The default speaker is refused for the radio microphone; another output plays the test vowel.
    c._apply(dict(action='radio_setting', field='output', value='スピーカー (KH3200V-Q)|Windows WASAPI'))
    with pytest.raises(ValueError, match='既定のスピーカー'):
        c._apply(dict(action='radio_test', seconds=1))
    c._apply(dict(action='radio_setting', field='output', value='スピーカー (UA-1G)|Windows WASAPI'))
    c._apply(dict(action='radio_setting', field='level', value=-12))
    for bad in (dict(field='level', value=0), dict(field='channel', value='x'), dict(field='frequency', value=5), dict(field='x', value='')):
        with pytest.raises(ValueError):
            c._apply(dict(action='radio_setting', **bad))
    c._apply(dict(action='radio_test', seconds=1))
    assert ('out', 2) in sd.opened and json.loads(c.status_bytes[5:])['radio_bench']['playing']
    c.radio_sound.finished.set()
    c._radio_tick(time.monotonic() + 2)
    bench = json.loads(c.status_bytes[5:])['radio_bench']
    assert not bench['playing'] and bench['output_text'].startswith('終わりました')
    c._apply(dict(action='radio_bench_view', open=False))   # hiding the tab closes the meter
    assert c.radio_meter is None and ('closed', 'in') in sd.opened


def test_rf_server_refuses_extra_args_it_does_not_know(tmp_path, monkeypatch):
    from core.rf.rf_server_args import unsupported
    assert unsupported(['--ralcwi-frequencies', '351287500', '--weak-demod']) == []   # the server accepts these now
    assert unsupported(['--dual-demod', '--foo', '3']) == ['--dual-demod', '--foo']
    c, own = _rf_controller(tmp_path, monkeypatch)
    c._apply(dict(action='rf_settings', mode='server', listen_host='0.0.0.0', token='k' * 16, iq_format='frames'))
    c._apply(dict(action='backend_args', value='--dual-demod'))
    with pytest.raises(ValueError, match='追加引数 --dual-demod はRFデータ配信サーバでは使えません'):
        c._apply(dict(action='start'))
    c._stop()
    assert not own.calls   # refused before anything opened
    c._apply(dict(action='backend_args', value='--ralcwi-frequencies 351287500'))
    c._apply(dict(action='start'))
    args = own.options['backend_args']
    assert args[args.index('--ralcwi-frequencies') + 1] == '351287500'
    c._stop()


def test_frame_delivery_client_shows_the_channels_without_a_spectrum(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.rf.backend_config import BackendConfig, apply_band
    from core.rf.remote_iq import FRAME_FORMAT, stream_metadata
    own = TunerSupervisor()
    from core.pipeline.multi_stack_dashboard import ChannelView
    view = ChannelView(5, rx_status='OPEN', csm='201240001', sacch={}, crc_percent=99.)
    # A frame-delivery server sends no IQ, so the client's aggregator never gets a spectrum.
    own.aggregator = SimpleNamespace(freq_error=None, channels={5: view}, spectrum=None, dqpsk={})
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    metadata = stream_metadata(apply_band(BackendConfig(), '351'), FRAME_FORMAT)
    monkeypatch.setattr('core.rf.remote_iq.fetch_metadata', lambda *a: metadata)
    c._apply(dict(action='rf_settings', mode='client', client_host='127.0.0.1', token='k' * 16))
    c._apply(dict(action='start'))
    deadline = time.monotonic() + 5
    while (c._rf_probe is None or c._rf_probe[1] is None) and time.monotonic() < deadline:
        time.sleep(.01)
    c._rf_tick()
    c._poll()
    status = json.loads(c.status_bytes[5:])
    assert c.has_data and status['has_data'] and status['spectrum_note'].startswith('フレーム配信のクライアントのため')
    assert c._receiving   # the open channel reaches the display
    c._stop()
    assert c._frames_raster is None and json.loads(c.status_bytes[5:])['spectrum_note'] == ''


def test_card_zoom_is_kept(tmp_path):
    c = make_controller(tmp_path, mock=True)
    assert json.loads(c.status_bytes[5:])['view']['card_zoom'] == 1.0
    c._apply(dict(action='view', name='card_zoom', value=0.1))
    assert json.loads(c.status_bytes[5:])['view']['card_zoom'] == 0.1
    c._apply(dict(action='view', name='card_zoom', value=0.456))
    assert c.preferences.get('card_zoom') == 0.46
    for bad in (0.05, 1.3, True, '0.5'):
        with pytest.raises(ValueError):
            c._apply(dict(action='view', name='card_zoom', value=bad))
    c.preferences.set('card_zoom', '0.7')   # QSettings keeps it as text
    assert c._view_preferences()['card_zoom'] == 0.7
    c.preferences.set('card_zoom', 'x')
    assert c._view_preferences()['card_zoom'] == 1.0


def test_iq_trigger_selection_helpers(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.pipeline.multi_stack_dashboard import ChannelView
    own = CaptureSupervisor()
    own.aggregator = SimpleNamespace(freq_error=None, channels={}, spectrum=None, dqpsk={}, iq_capture=None)
    monkeypatch.setattr('core.ui.controller.frame_from_aggregator', lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: own, holder_check=lambda: [])
    c._apply(dict(action='start'))

    def trigger():
        return json.loads(c.status_bytes[5:])['iq_capture']['trigger']

    c._apply(dict(action='iq_trigger', on=True))
    assert trigger()['warning'] and trigger()['summary'] == '条件なし'
    slots = sorted(c.slot_frequency)
    own.aggregator.channels = {slots[0]: ChannelView(slots[0], rx_status='OPEN', sacch={'UserCode': 137})}
    c._poll()
    t = trigger()
    assert t['seen_user_codes'] == [dict(code=137, slot=slots[0])]
    assert [ch['active'] for ch in t['channels']][0] is True and not t['channels'][1]['active']
    # user codes: toggle from the heard list, add several, toggle off, clear everything
    c._apply(dict(action='iq_trigger', toggle_user_code=137, add_user_codes='98, x 5'))
    assert trigger()['selected_user_codes'] == [5, 98, 137] and trigger()['warning'] == ''
    c._apply(dict(action='iq_trigger', toggle_user_code=98))
    assert trigger()['selected_user_codes'] == [5, 137]
    for bad in (dict(toggle_user_code=True), dict(toggle_user_code=-1), dict(add_user_codes=3), dict(set_channels='some')):
        with pytest.raises(ValueError):
            c._apply(dict(action='iq_trigger', **bad))
    # channels: all / only those receiving now / none; frequencies are kept apart from the channels
    c._apply(dict(action='iq_trigger', extra_frequencies='351.2625'))
    c._apply(dict(action='iq_trigger', set_channels='all'))
    assert trigger()['selected'] == slots and trigger()['extra_frequencies'] == '351.2625'
    c._apply(dict(action='iq_trigger', set_channels='none'))
    assert trigger()['selected'] == [] and trigger()['extra_frequencies'] == '351.2625'
    c._apply(dict(action='iq_trigger', set_channels='active'))
    assert trigger()['selected'] == [slots[0]]
    c._apply(dict(action='iq_trigger', extra_frequencies=''))
    assert trigger()['frequencies'] == f'CH{slots[0]:02d}'
    c._apply(dict(action='iq_trigger', clear_all=True))
    t = trigger()
    assert t['selected'] == [] and t['selected_user_codes'] == [] and t['warning']


def test_per_category_notification_sounds_follow_call_sound_until_set(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_sound_kind='warning'))
    audio = lambda: json.loads(c.status_bytes[5:])['audio']
    assert all(v['kind'] == 'inherit' for v in audio()['notify_sound_overrides'].values())
    c._apply(dict(action='test_notification', category='perf'))
    assert json.loads(c.status_bytes[5:])['notices'][-1]['sound_kind'] == 'warning'   # follows 通話開始
    c._apply(dict(action='notify', category='perf', notify_sound_kind='error'))
    c._apply(dict(action='test_notification', category='perf'))
    c._apply(dict(action='test_notification', category='health'))
    notices = json.loads(c.status_bytes[5:])['notices']
    assert notices[-2]['sound_kind'] == 'error' and notices[-1]['sound_kind'] == 'warning'
    assert audio()['notify_sound_kind'] == 'warning' and audio()['notify_sound_overrides']['perf']['kind'] == 'error'
    c._apply(dict(action='notify', category='perf', notify_sound_kind='inherit'))
    c._apply(dict(action='test_notification', category='perf'))
    assert json.loads(c.status_bytes[5:])['notices'][-1]['sound_kind'] == 'warning'


@pytest.mark.parametrize('request_', [dict(category='nope', notify_sound_kind='error'), dict(category=3, notify_sound_kind='error'),
                                      dict(category='call', notify_sound_kind='inherit'),
                                      dict(category='perf', notify_sound_kind='custom')])
def test_invalid_per_category_notification_sound_is_rejected(tmp_path, request_):
    c = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError):
        c._apply(dict(action='notify', **request_))
    assert c.audio.values == {}
    with pytest.raises(ValueError):
        c._apply(dict(action='test_notification', category='nope'))


def test_notified_csm_and_user_code_can_have_their_own_sound(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_csms='200100002', notify_user_codes='12', notify_sound_kind='warning'))
    status = lambda: json.loads(c.status_bytes[5:])
    assert [(r['key'], r['kind']) for r in status()['audio']['notify_entries']] == [('csm:200100002', 'inherit'), ('code:12', 'inherit')]
    c._apply(dict(action='notify', entry='csm:200100002', notify_sound_kind='error'))
    c._apply(dict(action='notify', entry='code:12', notify_sound_kind='question'))
    c._apply(dict(action='test_notification', entry='csm:200100002'))
    c._apply(dict(action='test_notification', entry='code:12'))
    c._apply(dict(action='test_notification'))
    notices = status()['notices']
    assert [n['sound_kind'] for n in notices[-3:]] == ['error', 'question', 'warning']
    c._apply(dict(action='notify', entry='csm:200100002', notify_sound_kind='inherit'))
    c._apply(dict(action='test_notification', entry='csm:200100002'))
    assert status()['notices'][-1]['sound_kind'] == 'warning'
    for bad in (dict(entry='csm:999', notify_sound_kind='error'), dict(entry=3, notify_sound_kind='error')):
        with pytest.raises(ValueError):
            c._apply(dict(action='notify', **bad))
    with pytest.raises(ValueError):
        c._apply(dict(action='test_notification', entry='code:99'))


def test_call_notice_prefers_the_matched_csm_sound(tmp_path):
    from app.call_notifier import Notice
    c = make_controller(tmp_path, mock=True)
    c._apply(dict(action='notify', notify_csms='200100002', notify_user_codes='12', notify_sound_kind='warning'))
    c._apply(dict(action='notify', entry='csm:200100002', notify_sound_kind='error'))
    c._apply(dict(action='notify', entry='code:12', notify_sound_kind='question'))
    c.slot_frequency = {1: 351_000_000}
    c.call_notifier.update = lambda *a, **k: [Notice(1, ('CSM', 'ユーザーコード'), '200100002', 12, False),
                                              Notice(1, ('ユーザーコード',), '555', 12, False),
                                              Notice(1, ('ユーザーコード',), '555', 99, False)]
    c.audio.memory = True
    c._notify_rules = lambda: object()
    assert c._check_notifications({1: object()}, 1.0)
    assert [n['sound_kind'] for n in c.notices[-3:]] == ['error', 'question', 'warning']


def test_iq_capture_from_selected_channels_names_the_file_and_uses_the_configured_seconds(tmp_path):
    from types import SimpleNamespace
    c = make_controller(tmp_path, mock=True)
    sent = []
    c.mock = False
    c.session_config = object()
    c.supervisor = SimpleNamespace(capture_iq=lambda path, seconds: sent.append((path.name, seconds)) or True)
    c.slot_frequency = {1: 351_212_500, 2: 351_225_000}
    c.preferences.set('capture_seconds', 45)
    c._apply(dict(action='iq_capture', slots=[2, 1]))
    assert sent[-1][1] == 45.0 and sent[-1][0].endswith('_sel_351.2125MHz_351.2250MHz.cf32')
    assert '351.2125MHz' in c.message
    c.capture = dict(active=False, text='')
    c._apply(dict(action='iq_capture'))
    assert sent[-1][0].count('_') == 1   # no slots: the plain timestamp name, as before
    c.capture = dict(active=False, text='')
    for bad in ([], [99], ['1'], [True], 'x'):
        with pytest.raises(ValueError):
            c._apply(dict(action='iq_capture', slots=bad))
    assert len(sent) == 2


def test_trigger_channels_can_be_added_and_removed_for_a_selection(tmp_path):
    c = make_controller(tmp_path, mock=True)
    c.slot_frequency = {1: 351_212_500, 2: 351_225_000, 3: 351_237_500}
    trigger = lambda: json.loads(c.status_bytes[5:])['iq_capture']['trigger']
    c._apply(dict(action='iq_trigger', channels=[1, 3], enabled=True))
    assert trigger()['selected'] == [1, 3]
    c._apply(dict(action='iq_trigger', channels=[3, 2], enabled=True))
    assert trigger()['selected'] == [1, 2, 3]
    c._apply(dict(action='iq_trigger', channels=[1, 2], enabled=False, on=True))
    assert trigger()['selected'] == [3] and trigger()['on'] is True
    c._apply(dict(action='iq_trigger', on=False))
    assert trigger()['on'] is False
    for bad in (dict(channels=[], enabled=True), dict(channels=[9], enabled=True), dict(channels=[1]),
                dict(channels=[True], enabled=True), dict(channels='1', enabled=True)):
        with pytest.raises(ValueError):
            c._apply(dict(action='iq_trigger', **bad))
    assert trigger()['selected'] == [3]


def test_trigger_summary_names_channels_as_the_history_does(tmp_path):
    from core.rf.channel_plan import BANDS
    band = next(b for b in BANDS if b.channels[0].display.startswith('3T'))
    c = make_controller(tmp_path, mock=True)
    c.slot_frequency = {i.slot_id: i.frequency_hz for i in band.channels}
    c._apply(dict(action='iq_trigger', channels=[1], enabled=True))
    summary = json.loads(c.status_bytes[5:])['iq_capture']['trigger']['summary']
    assert band.channels[0].display in summary and 'CH01' not in summary.replace(band.channels[0].display, '')
