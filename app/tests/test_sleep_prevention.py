# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes
import json
import sys
import threading

import pytest

from core.ui.sleep_prevention import SleepInhibitor, _WindowsPowerRequest, _ReasonContext, SYSTEM_REQUIRED
from test_native_controller import make_controller


def inhibitor(events):
    class Request:
        def acquire(self): events.append('acquire')
        def close(self): events.append('release')
    return SleepInhibitor(supported=True, factory=Request)


def test_request_is_balanced_and_repeated_status_polls_do_not_add_requests():
    events = []
    power = inhibitor(events)
    power.update(True)
    for _ in range(100): power.update(True)
    assert power.active and events == ['acquire']
    power.update(False)
    power.close()
    assert not power.active and events == ['acquire', 'release']


def test_reception_and_live_checkbox_control_only_the_owned_request(tmp_path):
    events = []
    power = inhibitor(events)
    controller = make_controller(tmp_path, mock=True, sleep_inhibitor=power)
    status = lambda: json.loads(controller.status_bytes[5:])['power']
    assert status() == {'prevent_sleep': True, 'active': False, 'error': ''}
    controller._apply({'action': 'start'})
    assert status()['active'] and events == ['acquire']
    controller._apply({'action': 'status'})
    assert events == ['acquire']
    controller._apply({'action': 'prevent_sleep', 'value': False})
    assert not status()['active'] and controller.preferences.get('power/prevent_sleep') is False
    controller._apply({'action': 'prevent_sleep', 'value': True})
    assert status()['active']
    controller._apply({'action': 'stop'})
    assert not status()['active'] and events == ['acquire', 'release', 'acquire', 'release']


@pytest.mark.parametrize('stored', ['false', False, '0'])
def test_disabled_setting_is_retained_on_start(tmp_path, stored):
    events = []
    controller = make_controller(tmp_path, mock=True, sleep_inhibitor=inhibitor(events))
    controller.preferences.set('power/prevent_sleep', stored)
    controller._apply({'action': 'start'})
    assert events == []
    controller._apply({'action': 'stop'})


@pytest.mark.parametrize('invalid', [None, 'true', 1, [], {}])
def test_sleep_setting_requires_a_boolean(tmp_path, invalid):
    controller = make_controller(tmp_path, mock=True)
    with pytest.raises(ValueError, match='sleep'):
        controller._apply({'action': 'prevent_sleep', 'value': invalid})


def test_shutdown_releases_request_even_if_stack_cleanup_raises(tmp_path, monkeypatch):
    events = []
    power = inhibitor(events)
    controller = make_controller(tmp_path, mock=True, sleep_inhibitor=power)
    controller._apply({'action': 'start'})
    controller.closed.set()
    monkeypatch.setattr(controller, '_stop', lambda: (_ for _ in ()).throw(RuntimeError('cleanup failed')))
    with pytest.raises(RuntimeError, match='cleanup failed'):
        controller.run()
    assert events == ['acquire', 'release'] and not power.active


def test_api_failure_is_reported_without_repeated_acquisition_attempts():
    attempts = []

    class FailedRequest:
        def acquire(self):
            attempts.append(1)
            raise OSError('power request failed')

    power = SleepInhibitor(supported=True, factory=FailedRequest)
    for _ in range(10): power.update(True)
    assert not power.active and power.error == 'power request failed' and len(attempts) == 1
    power.close()


def test_mock_and_unsupported_platforms_never_request_power():
    power = SleepInhibitor(supported=False, factory=lambda: pytest.fail('power API invoked'))
    power.update(True)
    assert not power.active


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows power API')
def test_real_system_request_can_be_released_from_another_thread():
    assert SYSTEM_REQUIRED == 1
    assert ctypes.sizeof(_ReasonContext) == (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)
    request = _WindowsPowerRequest()
    request.acquire()
    assert request.handle is not None
    try:
        thread = threading.Thread(target=request.close)
        thread.start()
        thread.join(2)
        assert not thread.is_alive() and request.handle is None
    finally:
        request.close()
