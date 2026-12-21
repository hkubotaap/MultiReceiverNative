# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Authenticated web recording library, conditional refresh, seeks and bounded live PCM."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import wave
import random
import struct

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXE = ROOT / 'native_ui/build/web_receiver_native.exe'
TOKEN = 'web-audio-test-access-key'
pytestmark = pytest.mark.skipif(os.name != 'nt' or not EXE.exists(), reason='native web receiver is not built')


def wav(path, seconds=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b'\x00\x10' * (8000 * seconds))


class Web:
    def __init__(self, ready):
        self.ready = ready
        self.cookie = ''

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.ready['port'], timeout=5)
        h = {'Cookie': self.cookie, **(headers or {})}
        if body is not None:
            body = json.dumps(body)
            h['Content-Type'] = 'application/json'
        connection.request(method, path, body, h)
        response = connection.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), data
        connection.close()
        return result

    def login(self):
        status, headers, _ = self.request('POST', '/api/login', {'password': TOKEN})
        assert status == 200
        self.cookie = headers['Set-Cookie'].split(';')[0]
        assert 'HttpOnly' in headers['Set-Cookie'] and 'SameSite=Strict' in headers['Set-Cookie']


@pytest.fixture
def web(tmp_path, request):
    data = tmp_path / 'data'
    wav(data / 'rec/2026-12-15/20261215_120000_351200000_live.wav')
    settings = tmp_path / 'settings.json'
    local_tap = getattr(request, 'param', '') == 'local'
    settings.write_text(json.dumps({'rf_token': TOKEN, 'rf_mode': 'local'}))
    ready = tmp_path / 'ready.json'
    with (tmp_path / 'web.log').open('wb') as log:
        process = subprocess.Popen([str(EXE), '--root', str(ROOT), '--settings', str(settings), '--data-dir', str(data),
                                    '--listen', '127.0.0.1', '--port', '0', '--ready-file', str(ready),
                                    *([] if local_tap else ['--no-receiver'])],
                                   stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists():
                assert process.poll() is None, (tmp_path / 'web.log').read_text(errors='replace')
                assert time.monotonic() < deadline
                time.sleep(0.03)
            yield Web(json.loads(ready.read_text())), data
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)


def test_login_is_required_and_logout_revokes_session(web):
    client, _ = web
    for path in ['/api/recordings', '/api/status', '/api/live']:
        assert client.request('GET', path)[0] == 401
    assert client.request('GET', '/')[0] == 200
    assert client.request('POST', '/api/login', {'password': 'bad'})[0] == 401
    assert client.request('POST', '/api/login', {'password': TOKEN}, {'Origin': 'http://elsewhere'})[0] == 403
    client.login()
    assert client.request('GET', '/api/status')[0] == 200
    assert client.request('POST', '/api/logout')[0] == 200
    assert client.request('GET', '/api/status')[0] == 401


def test_native_recording_columns_are_authenticated_and_bounded(web):
    client, data = web
    assert client.request('POST', '/api/details', [])[0] == 401
    client.login()
    records = json.loads(client.request('GET', '/api/recordings')[2])
    recording_id = records[0]['id']
    status, _, body = client.request('POST', '/api/details', [recording_id])
    assert status == 200
    detail = json.loads(body)[recording_id]
    assert len(detail['columns']) == 11
    assert detail['columns'][0] == '12/15 12:00:00'
    assert detail['columns'][7] == '-'
    assert client.request('POST', '/api/details', ['unknown'] * 17)[0] == 400
    assert json.loads(client.request('POST', '/api/details', ['../settings.json'])[2]) == {}


def test_catalog_is_conditional_and_new_files_change_the_revision(web):
    client, data = web
    client.login()
    status, headers, body = client.request('GET', '/api/recordings')
    assert status == 200
    records = json.loads(body)
    assert len(records) == 1 and records[0]['seconds'] == 1
    assert records[0]['date'] == '2026-12-15'
    status, _, body = client.request('GET', '/api/recordings', headers={'If-None-Match': headers['ETag']})
    assert status == 304 and body == b''
    wav(data / 'rec/2026-12-16/20261216_120000_467200000_live.wav', 2)
    time.sleep(4.1)
    status, latest, body = client.request('GET', '/api/recordings', headers={'If-None-Match': headers['ETag']})
    assert status == 200 and latest['ETag'] != headers['ETag']
    assert len(json.loads(body)) == 2
    assert client.request('GET', '/api/recordings', headers={'If-None-Match': latest['ETag']})[0] == 304


def test_wav_download_and_seek_ranges_are_exact(web):
    client, data = web
    client.login()
    recording = json.loads(client.request('GET', '/api/recordings')[2])[0]
    path = '/api/recordings/' + recording['id']
    original = next((data / 'rec').rglob('*.wav')).read_bytes()
    assert client.request('GET', path)[2] == original
    status, headers, body = client.request('GET', path, headers={'Range': 'bytes=10-29'})
    assert status == 206 and body == original[10:30]
    assert headers['Content-Range'] == f'bytes 10-29/{len(original)}'
    assert client.request('GET', path, headers={'Range': 'bytes=-12'})[2] == original[-12:]
    for value in ['bytes=9999999-', 'bytes=2-1', 'bytes=0-2,4-5', 'bytes=-0', 'bytes=x-']:
        assert client.request('GET', path, headers={'Range': value})[0] == 416
    assert client.request('GET', '/api/recordings/../../settings.json')[0] == 404
    assert client.request('GET', '/api/recordings/no-such-id')[0] == 404


def test_live_pcm_is_authenticated_and_receives_only_the_session_tap(web):
    client, _ = web
    client.login()
    connection = http.client.HTTPConnection('127.0.0.1', client.ready['port'], timeout=5)
    connection.request('GET', '/api/live', headers={'Cookie': client.cookie})
    response = connection.getresponse()
    assert response.status == 200
    payload = b'\x34\x12' * 3840
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(b'x' * 48 + payload, ('127.0.0.1', client.ready['pcm_port']))
        time.sleep(0.1)
        assert json.loads(client.request('GET', '/api/status')[2])['pcm_bytes'] == 0
        sender.sendto(client.ready['pcm_key'].encode() + payload, ('127.0.0.1', client.ready['pcm_port']))
    received = response.read(19200)
    assert payload in received
    assert json.loads(client.request('GET', '/api/status')[2])['pcm_bytes'] == len(payload)
    connection.close()


def test_unfinalized_wavs_do_not_enter_autoplay_catalog(web):
    client, data = web
    path = data / 'rec/incomplete.wav'
    wav(path)
    content = bytearray(path.read_bytes())
    content[40:44] = b'\0' * 4
    path.write_bytes(content)
    client.login()
    records = json.loads(client.request('GET', '/api/recordings')[2])
    assert len(records) == 1
    assert all(r['name'] != 'incomplete.wav' for r in records)


def test_local_stop_command_shuts_down_the_server_gracefully(web):
    client, _ = web
    done = subprocess.run([str(EXE), '--stop', '--port', str(client.ready['port'])], capture_output=True, timeout=10)
    assert done.returncode == 0, done.stderr
    deadline = time.monotonic() + 5
    while True:
        try:
            client.request('GET', '/')
        except OSError:
            break
        assert time.monotonic() < deadline
        time.sleep(0.05)


@pytest.mark.parametrize('web', ['local'], indirect=True)
def test_local_receiver_tap_is_published_and_removed_on_shutdown(web):
    client, data = web
    manifest = data / 'web_audio_tap.json'
    value = json.loads(manifest.read_text())
    assert value == {'port': client.ready['pcm_port'], 'key': client.ready['pcm_key']}
    done = subprocess.run([str(EXE), '--stop', '--port', str(client.ready['port'])], capture_output=True, timeout=10)
    assert done.returncode == 0
    deadline = time.monotonic() + 5
    while manifest.exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)


@pytest.mark.parametrize('publisher', ['environment', 'manifest'])
def test_native_decoder_feeds_web_pcm_and_saves_browser_playable_recordings(web, tmp_path, publisher):
    """Protocol voice -> conventional native decoder -> PCM tap and finalized WAV."""
    from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600
    executable = ROOT / 'native_ui/build/audio_service_native.exe'
    if not executable.exists():
        pytest.skip('native audio service is not built')
    client, data = web
    voice_server = socket.socket()
    voice_server.bind(('127.0.0.1', 0))
    voice_server.listen(1)
    voice_server.settimeout(10)
    options = tmp_path / 'audio_options.json'
    options.write_text(json.dumps({'recording': True, 'ai_denoise': False, 'ralcwi_decode': False,
                                  'min_recording_seconds': 0, 'record_crc_min_percent': 0}))
    stop = tmp_path / 'stop_audio'
    env = dict(os.environ, STD_T98_WEB_HEADLESS='1', STD_T98_WEB_NO_AI='1', DCR_RALCWI_AI_LIVE='0',
               STD_T98_WEB_PCM_PORT=str(client.ready['pcm_port']), STD_T98_WEB_PCM_KEY=client.ready['pcm_key'],
               STD_T98_MULTI_VOICE_SOCKET=f'127.0.0.1:{voice_server.getsockname()[1]}',
               STD_T98_MULTI_SECRET_RESULT_SOCKET='127.0.0.1:1')
    if publisher == 'manifest':
        env.pop('STD_T98_WEB_PCM_PORT', None)
        env.pop('STD_T98_WEB_PCM_KEY', None)
        (data / 'web_audio_tap.json').write_text(json.dumps({'port': client.ready['pcm_port'], 'key': client.ready['pcm_key']}))
    with (tmp_path / 'audio.log').open('wb') as log:
        process = subprocess.Popen([str(executable), '--headless', '--record-dir', str(data), '--audio-settings', str(options),
                                    '--stop-file', str(stop)], env=env, stdout=log, stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            voice, _ = voice_server.accept()
            rng = random.Random(7)
            for i in range(30):
                packet = VoiceBurstPacket(i, 2, 0, 0, i, VOICE_FORMAT_RAW_3600,
                                          bytes(rng.randrange(256) for _ in range(36)),
                                          {'mode': 3, 'crc_ok': True, 'parity_ok': True, 'missed': 0, 'csm': '200100002'}).encode()
                voice.sendall(struct.pack('>I', len(packet)) + packet)
                time.sleep(0.08)
            client.login()
            deadline = time.monotonic() + 10
            while json.loads(client.request('GET', '/api/status')[2])['pcm_bytes'] == 0:
                assert time.monotonic() < deadline, (tmp_path / 'audio.log').read_text(errors='replace')
                time.sleep(0.1)
            stop.write_text('stop')
            assert process.wait(timeout=10) == 0
            voice.close()
            records = json.loads(client.request('GET', '/api/recordings')[2])
            assert len(records) >= 2, (records, (tmp_path / 'audio.log').read_text(errors='replace'))
            assert any(r['name'].endswith('_live.wav') for r in records)
        finally:
            voice_server.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
