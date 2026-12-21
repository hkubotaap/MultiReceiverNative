# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RF mode integration at the native controller boundary (no real SDR)."""
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import pytest

from core.rf.remote_iq import IQServer
from core.rf.remote_iq import IQClient

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'app'
BUILD = ROOT / 'native_ui/build'
TOKEN = 'native-rf-network-test-token'
pytestmark = pytest.mark.skipif(os.name != 'nt' or not all((BUILD / name).is_file() for name in
                              ('controller_app_tool.exe', 'controller_specs.exe', 'controller_stack.exe')),
                              reason='native RF controller test tools are not built')


def invoke(program, request):
    done = subprocess.run([str(BUILD / program)], input=json.dumps(request).encode(), capture_output=True, timeout=40)
    assert done.returncode == 0, done.stderr.decode(errors='replace')
    return json.loads(done.stdout)


def controller(tmp_path, mode, requests, **settings):
    profiles = tmp_path / 'config/profiles'
    profiles.mkdir(parents=True, exist_ok=True)
    (tmp_path / 'data').mkdir(exist_ok=True)
    preferences = dict(rf_mode=mode, rf_token=TOKEN, **settings)
    settings_file = tmp_path / 'config/settings.json'
    settings_file.write_text(json.dumps(preferences), encoding='utf-8')
    reply = invoke('controller_app_tool.exe', dict(app_root=str(APP), distribution_root=str(tmp_path),
                   profile_directory=str(profiles), settings_path=str(settings_file),
                   audio_path=str(tmp_path / 'data/audio_settings.json'), requests=requests))
    assert reply['ok'], reply
    return reply['initial']


def metadata(wire):
    return dict(format=wire, sample_rate=800000.0, center_freq=467200000.0,
                channelizer=dict(num_channels=65, pfb_num_channels=128, resamp2_interp=4, channel_spacing=6250),
                demod=dict(squelch_threshold=-63.5, squelch_alpha=0.01))


def ticks():
    return [item for _ in range(20) for item in ({'sleep': 0.03}, {'poll': True})]


@pytest.mark.parametrize('wire', ['cs16', 'cs8', 'cf32', 'frames'])
def test_server_mode_reaches_native_stack(tmp_path, wire):
    steps = controller(tmp_path, 'server', [{'action': 'start'}, {'action': 'stop'}], rf_iq_format=wire,
                       **{'dqpsk/enabled': True, 'dqpsk/frequencies': 'invalid'})
    assert steps[0]['status']['state'] == 'running', steps[0]['status']['error']
    options = steps[0]['options'][0]
    assert options['rf_mode'] == 'server' and options['rf_token_set']
    args = options['backend_args']
    assert '--rf-listen' in args and args[args.index('--rf-iq-format') + 1] == wire
    assert ('--c-chanbank' in args) == (wire == 'frames')
    assert '--dqpsk-rtcm' not in args and TOKEN not in json.dumps(options)
    assert steps[-1]['status']['state'] == 'stopped'


@pytest.mark.parametrize('wire', ['cf32-le', 'cs16-scaled-le', 'cs8-scaled', 'frames-v1'])
def test_client_uses_remote_raster_and_restores_local_state(tmp_path, wire):
    server = IQServer('127.0.0.1', 0, metadata(wire), TOKEN)
    try:
        port = server.listener.getsockname()[1]
        steps = controller(tmp_path, 'client', [{'action': 'start'}, *ticks(), {'action': 'stop'}], rf_port=port)
    finally:
        server.close()
    assert steps[0]['status']['state'] == 'starting'
    running = next((s for s in steps if s['status']['state'] == 'running'), None)
    assert running, steps[-2]['status']['error']
    assert running['status']['rf']['remote_format'] == wire
    assert running['status']['channels'] == 65
    options = running['options'][0]
    assert options['rf_mode'] == 'client' and options['channel_count'] == 65
    args = options['backend_args']
    assert '--rf-remote' in args and '--band' not in args
    remote = Path(args[args.index('--config') + 1])
    assert not remote.exists(), 'temporary remote profile survived stop'
    assert steps[-1]['status']['rf']['remote_format'] is None
    assert steps[-1]['status']['state'] == 'stopped'
    assert steps[-1]['status']['channels'] == 30  # default local profile


def test_stop_during_metadata_does_not_start_a_late_session(tmp_path):
    server = IQServer('127.0.0.1', 0, metadata('cf32-le'), TOKEN)
    try:
        steps = controller(tmp_path, 'client', [{'action': 'start'}, {'action': 'stop'}, *ticks()],
                           rf_port=server.listener.getsockname()[1])
    finally:
        server.close()
    assert all(s['status']['state'] == 'stopped' and not s['options'] for s in steps[1:])


def test_failed_authentication_can_be_retried(tmp_path):
    server = IQServer('127.0.0.1', 0, metadata('cf32-le'), 'another-access-token')
    try:
        steps = controller(tmp_path, 'client', [{'action': 'start'}, *ticks(), {'action': 'start'}, *ticks()],
                           rf_port=server.listener.getsockname()[1])
    finally:
        server.close()
    assert steps[-1]['status']['state'] == 'stopped'
    assert 'RFサーバ' in steps[-1]['status']['error'] and not steps[-1]['options']


def test_frame_client_connects_with_dqpsk_preferences_preserved(tmp_path):
    server = IQServer('127.0.0.1', 0, metadata('frames-v1'), TOKEN)
    try:
        steps = controller(tmp_path, 'client', [{'action': 'start'}, *ticks()],
                           rf_port=server.listener.getsockname()[1], **{'dqpsk/enabled': True, 'dqpsk/frequencies': 'invalid',
                                                                       'demod/weak': True, 'demod/dual': True})
    finally:
        server.close()
    assert steps[-1]['status']['state'] == 'running', steps[-1]['status']['error']
    assert steps[-1]['status']['dqpsk']['enabled'] is True
    assert 'DQPSK' in steps[-1]['status']['message']
    args = steps[-1]['options'][0]['backend_args']
    assert '--dqpsk-rtcm' not in args and '--weak-demod' not in args and '--dual-demod' not in args


def test_frame_client_refuses_iq_controls(tmp_path):
    server = IQServer('127.0.0.1', 0, metadata('frames-v1'), TOKEN)
    try:
        steps = controller(tmp_path, 'client', [{'action': 'start'}, *ticks(),
                           {'action': 'rf_settings', 'correct_iq': False}, {'action': 'stop'}],
                           rf_port=server.listener.getsockname()[1])
    finally:
        server.close()
    assert steps[-2]['status']['state'] == 'running'
    assert 'IQ' in steps[-2]['status']['error']
    assert steps[-2]['status']['rf']['correct_iq'] is True


@pytest.mark.parametrize('extra', ['--replay a.cf32', '--rf-port 9999'])
def test_server_rejects_python_only_or_conflicting_arguments(tmp_path, extra):
    steps = controller(tmp_path, 'server', [{'action': 'start'}], backend_args=extra)
    assert steps[-1]['status']['state'] == 'stopped'
    assert steps[-1]['status']['error'] and not steps[-1]['options']


def test_server_resolution_does_not_require_python(tmp_path):
    reply = invoke('controller_specs.exe', dict(options=dict(repo_root=str(tmp_path / 'app'), rf_mode='server',
                   rf_token=TOKEN, service_python='missing-service.exe', backend_python='missing-backend.exe')))
    assert 'error' not in reply, reply
    assert [p['name'] for p in reply['processes']] == ['backend']
    assert TOKEN not in json.dumps(reply['processes'][0]['args'])


def test_missing_native_rf_program_is_an_explicit_error(tmp_path):
    reply = invoke('controller_stack.exe', dict(options=dict(repo_root=str(tmp_path / 'app'), rf_mode='server',
                   rf_token=TOKEN), duration=0.1))
    assert 'Cバックエンド' in reply['error'] and 'Python' in reply['error']


def test_iq_server_ignores_local_demodulation_preferences(tmp_path):
    steps = controller(tmp_path, 'server', [{'action': 'start'}, {'action': 'stop'}],
                       **{'demod/weak': True, 'demod/dual': True})
    assert steps[0]['status']['state'] == 'running', steps[0]['status']['error']
    assert '--weak-demod' not in steps[0]['options'][0]['backend_args']
    assert '--dual-demod' not in steps[0]['options'][0]['backend_args']


def test_real_controller_process_initializes_and_shuts_down(tmp_path):
    """Exercise the production entry point, including its Controller stack allocation."""
    from core.ui.controller import packet, receive, shutdown_controller
    exe = next((p for p in (ROOT / 'native_ui/bin/pending/controller_native.exe',
                           ROOT / 'native_ui/bin/controller_native.exe') if p.is_file()), None)
    if exe is None:
        pytest.skip('controller_native.exe is missing')
    app = tmp_path / 'app'
    app.mkdir()
    ready = tmp_path / 'ready.json'
    with (tmp_path / 'controller.log').open('wb') as log:
        process = subprocess.Popen([str(exe), '--app-root', str(app), '--ready-file', str(ready), '--fake-stack',
                                    '--parent-pid', str(os.getpid()), '--no-follower'],
                                   stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 15
            while not ready.exists():
                assert process.poll() is None, (tmp_path / 'controller.log').read_text(errors='replace')
                assert time.monotonic() < deadline, 'controller did not become ready'
                time.sleep(0.05)
            session = json.loads(ready.read_text(encoding='utf-8'))
            with socket.create_connection(('127.0.0.1', session['port']), timeout=5) as client:
                client.sendall(packet(1, json.dumps(dict(token=session['token'])).encode()))
                kind, body = receive(client)
                assert kind == 1
                assert json.loads(body)['state'] == 'stopped'
            shutdown_controller(session)
            assert process.wait(timeout=10) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


@pytest.mark.parametrize('wire,mode', [('cf32-le', 'iq'), ('cs16-scaled-le', 'iq'), ('cs8-scaled', 'iq'), ('frames-v1', 'frames')])
def test_c_server_to_c_client(tmp_path, wire, mode):
    import test_rf_backend_server as reference
    program = Path(os.environ.get('STD_T98_RF_BACKEND_TEST_EXE') or ROOT / 'app/core/rf/chanbank/rf_backend.exe')
    if not program.exists() or not reference.CAPTURE.exists():
        pytest.skip('fresh RF backend or IQ capture is missing')
    port = reference.free_port()
    plan_path = reference.make_plan(tmp_path, wire, mode, port)
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    env = reference.environment()
    server = subprocess.Popen([str(program), '--plan', str(plan_path), '--replay', str(reference.CAPTURE),
                               '--seconds', '4', '--wait-for-reader', '--app-root', str(APP)],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    client = None
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                probe = IQClient('127.0.0.1', port, reference.TOKEN, metadata_only=True, timeout=1)
                expected = probe.metadata
                probe.close()
                break
            except OSError:
                assert server.poll() is None, server.stderr.read().decode(errors='replace')
                assert time.monotonic() < deadline
                time.sleep(0.05)
        client_plan = tmp_path / 'client.json'
        if mode == 'frames':
            client_plan.write_text(json.dumps(dict(version=1, relay=dict(host='127.0.0.1', port=port))), encoding='utf-8')
        else:
            del plan['server']
            plan['remote'] = dict(host='127.0.0.1', port=port, format=wire, sample_rate=expected['sample_rate'])
            client_plan.write_text(json.dumps(plan), encoding='utf-8')
        # The authenticated metadata is checked again when the stream is opened.
        env['STD_T98_RF_METADATA'] = json.dumps(expected, separators=(',', ':'))
        # The C server's metadata text is generated by make_plan with the same serialization.
        if mode == 'frames':
            frame_port = reference.free_port()
            env['STD_T98_MULTI_FRAME_SOCKET'] = f'127.0.0.1:{frame_port}'
            client = subprocess.Popen([str(program), '--plan', str(client_plan), '--radio', '--app-root', str(APP)],
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            reader = None
            while reader is None:
                try:
                    reader = socket.create_connection(('127.0.0.1', frame_port), timeout=1)
                except OSError:
                    assert client.poll() is None, client.stderr.read().decode(errors='replace')
                    assert time.monotonic() < deadline
                    time.sleep(0.03)
            with reader:
                reader.settimeout(10)
                data = reader.recv(65536)
                assert data, 'C frame relay delivered no packets'
        else:
            done = subprocess.run([str(program), '--plan', str(client_plan), '--radio', '--seconds', '2', '--sample-clock',
                                   '--frames-out', str(tmp_path / 'frames.bin'), '--app-root', str(APP)],
                                  env=env, capture_output=True, timeout=30)
            assert done.returncode == 0, done.stderr.decode(errors='replace')
            assert b'remote IQ:' in done.stdout
            assert (tmp_path / 'frames.bin').stat().st_size > 0
    finally:
        if client is not None:
            client.kill()
            client.communicate(timeout=10)
        server.kill()
        server.communicate(timeout=10)
