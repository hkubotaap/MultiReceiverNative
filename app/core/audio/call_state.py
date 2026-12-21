# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""core.audio.call_boundary.ChangeConfirm and the secret-key search window on the C state machines
(native_ui/src/call_state.c, in protocol_core).

``change_confirm()`` / ``secret_state()`` return the C-backed objects, or the Python reference when
protocol_core has no cc_*/sw_* functions (an older build) or a key does not fit the C layout.
"""
import ctypes
import json
from collections import deque
from pathlib import Path

from core.audio.call_boundary import REQUIRED, ChangeConfirm

_NATIVE = Path(__file__).resolve().parents[1] / "native"
KINDS = {"codec": 0, "mode": 1, "uc": 2}
_library = []


def library():
    """protocol_core with the cc_*/sw_* functions, or None."""
    if not _library:
        lib = None
        try:
            manifest = _NATIVE / "protocol_core.json"
            lib = ctypes.CDLL(str(_NATIVE / json.loads(manifest.read_text(encoding="utf-8"))["library"]))
            if not hasattr(lib, "cc_new"):
                lib = None
            else:
                vp, i, i64 = ctypes.c_void_p, ctypes.c_int, ctypes.c_int64
                lib.cc_new.argtypes = [i]
                lib.cc_new.restype = vp
                lib.cc_free.argtypes = [vp]
                lib.cc_observe.argtypes = [vp, i, i, i, i64, i, i64]
                lib.cc_deviating.argtypes = [vp, i, i]
                lib.cc_reset.argtypes = [vp, i]
                lib.sw_new.argtypes = [i, i, i]
                lib.sw_new.restype = vp
                lib.sw_free.argtypes = [vp]
                lib.sw_start.argtypes = [vp]
                lib.sw_stop.argtypes = [vp]
                lib.sw_clear.argtypes = [vp]
                lib.sw_push.argtypes = [vp, ctypes.c_char_p, i]
                lib.sw_count.argtypes = [vp]
                lib.sw_burst.argtypes = [vp, i, vp, i]
                lib.sw_get.argtypes = [vp, i]
                lib.sw_get.restype = i64
                lib.sw_set.argtypes = [vp, i, i64]
                lib.sw_request.argtypes = [vp, i64, vp, i, ctypes.POINTER(i)]
                lib.sw_sent.argtypes = [vp, i64]
        except (OSError, KeyError, ValueError):
            lib = None
        _library.append(lib)
    return _library[0]


def _number(value, names):
    """The C state compares int64 values: bool and int (mode, user code) as they are, the codec's names
    (str, e.g. 'ambe2') by a number per distinct name. Anything else cannot be compared by equality in C."""
    if isinstance(value, str):
        return names.setdefault(value, len(names))
    if type(value) in (bool, int) and -(2 ** 63) <= value < 2 ** 63:
        return int(value)
    raise TypeError(f"unsupported call-state value: {value!r}")


class NativeChangeConfirm:
    """ChangeConfirm's interface; keys are (channel, "codec" | "mode" | "uc")."""

    def __init__(self, required=REQUIRED):
        self._lib = library()
        self._names = {}   # codec name -> number
        self._handle = self._lib.cc_new(int(required))
        if not self._handle:
            raise MemoryError("cc_new")

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            self._lib.cc_free(handle)

    def observe(self, key, current, value):
        channel, kind = key
        return bool(self._lib.cc_observe(
            self._handle, channel, KINDS[kind], current is not None,
            _number(current, self._names) if current is not None else 0,
            value is not None, _number(value, self._names) if value is not None else 0))

    def deviating(self, key):
        channel, kind = key
        return bool(self._lib.cc_deviating(self._handle, channel, KINDS[kind]))

    def reset(self, *prefix):
        if len(prefix) != 1:
            raise ValueError("the native ChangeConfirm resets one channel")
        self._lib.cc_reset(self._handle, prefix[0])


def change_confirm(required=REQUIRED):
    return NativeChangeConfirm(required) if library() is not None else ChangeConfirm(required)


class _Window:
    """burst_window of a native secret state: the deque calls the service makes."""

    def __init__(self, state):
        self._state = state

    def clear(self):
        self._state._lib.sw_clear(self._state._handle)

    def append(self, payload):
        if not self._state._lib.sw_push(self._state._handle, bytes(payload), len(payload)):
            raise ValueError("burst payload longer than the window slot")

    def __len__(self):
        return self._state._lib.sw_count(self._state._handle)

    def __iter__(self):
        buffer = ctypes.create_string_buffer(64)
        for index in range(len(self)):
            size = self._state._lib.sw_burst(self._state._handle, index, buffer, 64)
            yield buffer.raw[:size]


def _field(index, cast):
    def get(self):
        return cast(self._lib.sw_get(self._handle, index))

    def put(self, value):
        self._lib.sw_set(self._handle, index, int(value))
    return property(get, put)


class NativeSecretState:
    """SecretChannelState on the C window: the same attributes, plus request_window()."""

    session_id = _field(0, int)
    secret_active = _field(1, bool)
    active_key = _field(2, int)
    pending_request = _field(3, bool)
    last_request_burst_index = _field(4, int)

    def __init__(self, active_key=0, min_bursts=5, max_bursts=10, recheck=10):
        self._lib = library()
        self._handle = self._lib.sw_new(min_bursts, max_bursts, recheck)
        if not self._handle:
            raise MemoryError("sw_new")
        self.burst_window = _Window(self)
        self.active_key = active_key

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            self._lib.sw_free(handle)

    def request_window(self, burst_index):
        """The bursts to send in a key request now (a list, oldest first), or None when none is due."""
        buffer = ctypes.create_string_buffer(64 * 10)
        size = ctypes.c_int()
        count = self._lib.sw_request(self._handle, burst_index, buffer, len(buffer), ctypes.byref(size))
        if not count:
            return None
        return buffer.raw[:size.value], count

    def sent(self, burst_index):
        self._lib.sw_sent(self._handle, burst_index)


def secret_state(factory, **kwargs):
    """A native secret state when protocol_core has it, else the Python dataclass ``factory``."""
    return NativeSecretState(**kwargs) if library() is not None else factory(**kwargs)
