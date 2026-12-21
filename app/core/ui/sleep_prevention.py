# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Process-owned Windows power requests, active only during reception.

Uses SystemRequired, leaving the display timeout and explicit user sleep alone.
Unlike SetThreadExecutionState, a request handle is independent of its thread.
"""
import ctypes
import sys

SYSTEM_REQUIRED = 1


class _DetailedReason(ctypes.Structure):
    _fields_ = [('module', ctypes.c_void_p), ('reason_id', ctypes.c_uint32),
                ('count', ctypes.c_uint32), ('strings', ctypes.POINTER(ctypes.c_wchar_p))]


class _Reason(ctypes.Union):
    _fields_ = [('detailed', _DetailedReason), ('simple', ctypes.c_wchar_p)]


class _ReasonContext(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint32), ('flags', ctypes.c_uint32), ('reason', _Reason)]


class _WindowsPowerRequest:
    def __init__(self):
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
        self.kernel.PowerCreateRequest.restype = ctypes.c_void_p
        self.kernel.PowerSetRequest.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.kernel.PowerSetRequest.restype = ctypes.c_int
        self.kernel.PowerClearRequest.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.kernel.PowerClearRequest.restype = ctypes.c_int
        self.kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        self.kernel.CloseHandle.restype = ctypes.c_int
        self.handle = None

    def acquire(self):
        context = _ReasonContext()
        context.version, context.flags = 0, 1  # POWER_REQUEST_CONTEXT_VERSION / SIMPLE_STRING
        context.reason.simple = 'MultiReceiver Nativeで無線を受信しています'
        handle = self.kernel.PowerCreateRequest(ctypes.byref(context))
        if handle in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        if not self.kernel.PowerSetRequest(handle, SYSTEM_REQUIRED):
            error = ctypes.get_last_error()
            self.kernel.CloseHandle(handle)
            raise ctypes.WinError(error)
        self.handle = handle

    def close(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            try:
                if not self.kernel.PowerClearRequest(handle, SYSTEM_REQUIRED):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                self.kernel.CloseHandle(handle)


class SleepInhibitor:
    def __init__(self, *, supported=None, factory=_WindowsPowerRequest):
        self.supported = sys.platform == 'win32' if supported is None else supported
        self.factory = factory
        self.request = None
        self.wanted = False
        self.error = ''

    @property
    def active(self):
        return self.request is not None

    def update(self, wanted):
        wanted = bool(wanted and self.supported)
        if wanted == self.wanted:
            return
        self.wanted = wanted
        self.error = ''
        try:
            if wanted:
                request = self.factory()
                request.acquire()
                self.request = request
            else:
                request, self.request = self.request, None
                if request is not None:
                    request.close()
        except OSError as exc:
            self.error = str(exc)

    def close(self):
        self.update(False)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
