"""core.audio.call_state (C) against the Python references: ChangeConfirm and the secret-key request window."""
import random
from collections import deque

import pytest

from core.audio import call_state
from core.audio.call_boundary import ChangeConfirm

pytestmark = pytest.mark.skipif(call_state.library() is None, reason="protocol_core has no call-state functions")

MIN, MAX, RECHECK = 5, 10, 10


def test_change_confirm_matches_the_reference_on_random_observations():
    rng = random.Random(7)
    for required in (1, 2, 3):
        reference, native = ChangeConfirm(required), call_state.NativeChangeConfirm(required)
        for _ in range(20000):
            key = (rng.randrange(0, 31), rng.choice(("codec", "mode", "uc")))
            kind = key[1]
            pool = ((None, 'ambe2', 'ralcwi', 'tokuder') if kind == 'codec'
                    else (None, False, True) if kind == 'mode' else (None, 0, 1, 2, 7, 1000000))
            current, value = rng.choice(pool), rng.choice(pool)
            assert native.observe(key, current, value) == reference.observe(key, current, value)
            assert native.deviating(key) == reference.deviating(key)
            if rng.random() < .02:
                channel = rng.randrange(0, 31)
                reference.reset(channel)
                native.reset(channel)
        for channel in range(31):
            for kind in ("codec", "mode", "uc"):
                assert native.deviating((channel, kind)) == reference.deviating((channel, kind))


def test_change_confirm_booleans_and_two_in_a_row():
    native = call_state.NativeChangeConfirm()
    key = (3, "mode")
    assert native.observe(key, False, True) is False
    assert native.deviating(key)
    assert native.observe(key, False, None) is False          # no information: neither counts nor cancels
    assert native.deviating(key)
    assert native.observe(key, False, True) is True
    assert not native.deviating(key)
    assert native.observe(key, False, True) is False          # one again
    assert native.observe(key, False, False) is False         # the adopted value cancels
    assert not native.deviating(key)


class Reference:
    """SecretChannelState and _maybe_send_secret_request as the service wrote them in Python."""

    def __init__(self):
        self.session_id, self.secret_active, self.active_key, self.pending_request = 0, False, 0, False
        self.last_request_burst_index = -RECHECK
        self.burst_window = deque(maxlen=MAX)

    def start(self):
        self.session_id += 1
        self.secret_active = True
        self.pending_request = False
        self.last_request_burst_index = -RECHECK
        self.burst_window.clear()

    def stop(self):
        self.secret_active = False
        self.pending_request = False
        self.last_request_burst_index = -RECHECK
        self.burst_window.clear()

    def request(self, burst_index):
        if self.pending_request or len(self.burst_window) < MIN:
            return None
        if self.last_request_burst_index < 0:
            window = list(self.burst_window)[-MIN:]
        else:
            if burst_index - self.last_request_burst_index < RECHECK or len(self.burst_window) < MAX:
                return None
            window = list(self.burst_window)[-MAX:]
        return b"".join(window), len(window)


def test_secret_window_matches_the_reference_on_random_events():
    rng = random.Random(11)
    reference, native = Reference(), call_state.NativeSecretState(0, MIN, MAX, RECHECK)
    burst_index = 0
    for _ in range(30000):
        action = rng.random()
        if action < .02:
            reference.start()
            native.burst_window.clear()
            native.session_id += 1
            native.secret_active = True
            native.pending_request = False
            native.last_request_burst_index = -RECHECK
        elif action < .04:
            reference.stop()
            native.secret_active = False
            native.pending_request = False
            native.last_request_burst_index = -RECHECK
            native.burst_window.clear()
        elif action < .08:
            reference.pending_request = native.pending_request = False
            reference.burst_window.clear()
            native.burst_window.clear()
        else:
            burst_index += rng.randrange(1, 4)
            payload = bytes(rng.randrange(256) for _ in range(rng.choice((28, 28, 28, 7, 0))))
            reference.burst_window.append(payload)
            native.burst_window.append(payload)
            due = native.request_window(burst_index)
            assert due == reference.request(burst_index)
            if due is not None and rng.random() < .8:
                native.sent(burst_index)
                reference.pending_request = True
                reference.last_request_burst_index = burst_index
        assert list(native.burst_window) == list(reference.burst_window)
        assert (native.session_id, native.secret_active, native.active_key, native.pending_request,
                native.last_request_burst_index) == (reference.session_id, reference.secret_active,
                                                     reference.active_key, reference.pending_request,
                                                     reference.last_request_burst_index)


def test_oversized_burst_is_refused():
    state = call_state.NativeSecretState()
    with pytest.raises(ValueError):
        state.burst_window.append(bytes(65))
