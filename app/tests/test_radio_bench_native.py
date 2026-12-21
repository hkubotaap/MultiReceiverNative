# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native radio tab helper against the Python reference, with hardware-free PortAudio."""
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time

import numpy as np
import pytest

from core.audio.radio_bench import vowel_sound
from core.ui.radio_bench_host import RadioBench

ROOT = Path(__file__).resolve().parents[2]
EXE = ROOT / 'native_ui/bin/pending/radio_bench_native.exe'
if not EXE.is_file():
    EXE = ROOT / 'native_ui/bin/radio_bench_native.exe'
DLL = ROOT / 'native_ui/build/test_radio_portaudio.dll'
pytestmark = pytest.mark.skipif(not EXE.is_file() or not DLL.is_file(), reason='native radio bench not built')


class FakeSd:
    @staticmethod
    def query_hostapis(i):
        return {'name': ('MME', 'Windows WASAPI')[i]}

    @staticmethod
    def query_devices():
        rows = [('ReSpeaker USB Mic Array', 0, 6, 0),
                ('Speakers (Realtek(R) Audio)', 0, 0, 2), ('USB Audio', 0, 0, 2),
                ('Speakers (Realtek(R) Audio)', 1, 0, 2), ('Sound Mapper', 0, 0, 2),
                ('ReSpeaker USB Mic Array', 1, 6, 0), ('入力テスト', 1, 1, 0)]
        return [dict(name=n, hostapi=h, max_input_channels=i, max_output_channels=o)
                for n, h, i, o in rows]


class Helper:
    def __init__(self, dll=DLL, **env):
        self.p = subprocess.Popen([str(EXE), str(dll)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=dict(os.environ, **env))
        self.lines = queue.Queue()
        self.ident = 0
        self.events = []

        def read():
            for line in self.p.stdout:
                self.lines.put(json.loads(line))
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def call(self, op, values=None, **kw):
        self.ident += 1
        self.p.stdin.write((json.dumps(dict(id=self.ident, op=op, values=values or {}, **kw),
                                      ensure_ascii=False) + '\n').encode('utf-8'))
        self.p.stdin.flush()
        while True:
            msg = self.lines.get(timeout=10)
            if msg.get('id') == self.ident:
                return msg
            self.events.append(msg)

    def opened(self, values=None):
        assert self.call('view', values, open=True)['ok']
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self.call('status', values)['status']
            if status.get('open'):
                return status
            time.sleep(.02)
        pytest.fail('device enumeration did not finish')

    def close(self):
        try:
            assert self.call('quit')['ok']
            assert self.p.wait(timeout=5) == 0
        finally:
            if self.p.poll() is None:
                self.p.kill()
            self.reader.join(timeout=2)


@pytest.fixture
def helper():
    h = Helper()
    try:
        yield h
    finally:
        h.close()


@pytest.mark.parametrize('values', [{},
    dict(radio_input=True, radio_input_device=''),
    dict(radio_input=True, radio_input_device='消えた入力|MME', radio_output_device='Gone|MME',
         radio_input_frequency=351200000, frequencies={'1': 351293750, '2': 351300000},
         radio_input_channel='processed', radio_output_level_db=-6),
    dict(radio_input=True),
])
def test_device_lists_and_status_match_python(helper, values):
    reference = RadioBench(FakeSd())
    reference.view(True, values)
    deadline = time.monotonic() + 3
    while not reference.status().get('open') and time.monotonic() < deadline:
        reference.tick()
        time.sleep(.01)
    assert helper.opened(values) == json.loads(json.dumps(reference.status()))
    assert helper.call('view', values, open=False)['status'] == {'open': False}
    assert helper.opened(values) == json.loads(json.dumps(reference.status(values)))


@pytest.mark.parametrize('field,value', [
    ('input', ''), ('input', '入力テスト|Windows WASAPI'), ('input', 'あ' * 512),
    ('input', 'あ' * 513), ('input', 'x' * 513), ('input', True),
    ('channel', 'raw'), ('channel', 'processed'), ('channel', 'bad'), ('channel', 0),
    ('frequency', 0), ('frequency', 351200000), ('frequency', 351206250),
    ('frequency', 351200001), ('frequency', True), ('frequency', 0.0),
    ('output', ''), ('output', 'USB Audio|MME'), ('output', False), ('output', 'x' * 513),
    ('level', -60), ('level', -20.5), ('level', -6), ('level', -5.9),
    ('level', -60.1), ('level', True), ('level', '-20'), ('bad', 0),
])
def test_settings_match_reference(helper, field, value):
    values = dict(radio_input=True, radio_input_device='', frequencies={'1': 351200000},
                  radio_input_frequency=351206250)
    req = dict(field=field, value=value)
    result = helper.call('setting', values, request=req)
    try:
        expected = RadioBench(FakeSd()).setting(req, values)
    except ValueError as exc:
        assert not result['ok'] and result['error'] == str(exc)
    else:
        assert result['ok'] and result['audio'] == expected


@pytest.mark.parametrize('mode,peak', [('raw', '-12.0'), ('processed', '-18.1')])
def test_meter_uses_correct_respeaker_column(helper, mode, peak):
    values = dict(radio_input=True, radio_input_device='respeaker', radio_input_channel=mode)
    helper.opened(values)
    assert helper.call('meter', values, on=True)['status']['meter']
    time.sleep(.25)
    status = helper.call('status', values)['status']
    assert f'ピーク {peak} dBFS' in status['meter_text']
    assert helper.call('view', values, open=False)['status'] == {'open': False}


@pytest.mark.parametrize('key', ['Speakers (Realtek(R) Audio)|MME',
    'Speakers (Realtek(R) Audio)|Windows WASAPI', 'Sound Mapper|MME'])
def test_default_speaker_refused_across_host_apis(helper, key):
    values = dict(radio_output_device=key)
    helper.opened(values)
    result = helper.call('test', values, request=dict(seconds=1))
    assert not result['ok'] and '既定のスピーカー' in result['error']
    assert not result['status']['playing']


def test_native_vowel_matches_numpy_and_completes(tmp_path):
    path = tmp_path / 'probe.f32'
    h = Helper(RADIO_FAKE_WAVE=str(path))
    values = dict(radio_output_device='USB Audio|MME', radio_output_level_db=-20)
    try:
        h.opened(values)
        assert h.call('test', values, request=dict(seconds=1))['ok']
        time.sleep(.25)
        status = h.call('status', values)['status']
        assert not status['playing'] and status['output_text'] == '終わりました（1.0 秒）'
        wave = np.fromfile(path, '<f4')
        expected = vowel_sound(44100, 1, -20)
        np.testing.assert_allclose(wave[:len(expected)], expected, atol=2e-7, rtol=2e-5)
        assert np.all(wave[len(expected):] == 0)
    finally:
        h.close()


def test_play_stop_and_reentry():
    h = Helper(RADIO_FAKE_HOLD='1')
    values = dict(radio_output_device='USB Audio|MME')
    try:
        h.opened(values)
        assert h.call('test', values, request=dict(seconds=30))['status']['playing']
        assert not h.call('test', values, request=dict(seconds=1))['ok']
        result = h.call('test', values, request=dict(stop=True))
        assert not result['status']['playing'] and result['status']['output_text'] == '止めました'
    finally:
        h.close()


def test_missing_dll_leaves_settings_usable(tmp_path):
    h = Helper(tmp_path / 'missing.dll')
    try:
        status = h.opened()
        assert len(status['inputs']) == 3 and len(status['outputs']) == 1
        result = h.call('meter', dict(radio_input=True), on=True)
        assert result['ok'] and not result['status']['meter']
        assert result['status']['meter_text'].startswith('開けません:')
    finally:
        h.close()


@pytest.mark.parametrize('variable', ['RADIO_FAKE_OPEN_FAIL', 'RADIO_FAKE_START_FAIL'])
def test_failed_stream_is_reported_and_closed(variable):
    h = Helper(**{variable: '1'})
    try:
        h.opened()
        result = h.call('meter', dict(radio_input=True), on=True)
        assert result['ok'] and not result['status']['meter']
        assert 'fake device failure' in result['status']['meter_text']
        result = h.call('test', dict(radio_output_device='USB Audio|MME'), request=dict(seconds=1))
        assert not result['ok'] and not result['status']['playing']
    finally:
        h.close()


def test_device_scan_does_not_block_initial_reply():
    h = Helper(RADIO_FAKE_INIT_MS='600')
    try:
        begin = time.monotonic()
        result = h.call('view', open=True)
        assert time.monotonic() - begin < .4
        assert result['status'] == dict(open=False, loading=True)
    finally:
        h.close()


def test_controller_default_radio_path_needs_no_python(tmp_path):
    tool = ROOT / 'native_ui/build/controller_app_tool.exe'
    if not tool.is_file():
        pytest.skip('controller app tool not built')
    app = tmp_path / 'app'
    app.mkdir()
    program = tmp_path / 'native_ui/bin/radio_bench_native.exe'
    library = tmp_path / 'python/Lib/site-packages/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll'
    for src, dest in [(EXE, program), (DLL, library)]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    request = dict(app_root=str(app), distribution_root=str(tmp_path),
                   profile_directory=str(tmp_path / 'config/profiles'),
                   settings_path=str(tmp_path / 'config/settings.json'),
                   audio_path=str(tmp_path / 'data/audio_settings.json'), vocoders=[],
                   requests=[dict(action='radio_bench_view', open=True),
                             dict(action='radio_setting', field='input', value='respeaker'),
                             dict(action='radio_meter', on=True),
                             dict(action='radio_meter', on=False),
                             dict(action='radio_bench_view', open=False)])
    result = subprocess.run([str(tool)], input=json.dumps(request).encode(), capture_output=True,
                            env=dict(os.environ, PATH='', STD_T98_SERVICE_PYTHON='missing-python.exe'), timeout=15)
    answer = json.loads(result.stdout)
    assert answer['ok'], answer
    steps = answer['initial']
    # The first entry is the controller's initial status, followed by each request.
    radio = [s['status']['radio_bench'] for s in steps]
    assert any(s.get('open') and s.get('meter') for s in radio), answer
    assert radio[-1] == {'open': False}
    settings = json.loads((tmp_path / 'data/audio_settings.json').read_text(encoding='utf-8'))
    assert settings['radio_input'] is True and settings['radio_input_device'] == 'respeaker'


def test_generated_copy_is_current():
    from tools.export_radio_bench_texts import source
    assert (ROOT / 'native_ui/audio/radio_bench_texts.inc').read_text(encoding='utf-8') == source()


@pytest.mark.parametrize('seconds', [None, 0, 31, True, 1.0, 2**32+1])
def test_test_sound_duration_is_validated(helper, seconds):
    reply = helper.call('test', request=dict(seconds=seconds))
    assert not reply['ok'] and reply['error'] == 'Invalid test sound length'


def test_pipe_eof_closes_active_streams(tmp_path):
    log = tmp_path / 'lifecycle.log'
    h = Helper(RADIO_FAKE_LOG=str(log), RADIO_FAKE_HOLD='1')
    values = dict(radio_input=True, radio_output_device='USB Audio|MME')
    try:
        h.opened(values)
        assert h.call('meter', values, on=True)['status']['meter']
        assert h.call('test', values, request=dict(seconds=30))['status']['playing']
        h.p.stdin.close()
        assert h.p.wait(timeout=5) == 0
        h.reader.join(timeout=2)
        events = log.read_text().splitlines()
        assert events.count('open') == events.count('abort') == events.count('close') == 2
    finally:
        if h.p.poll() is None:
            h.p.kill()
