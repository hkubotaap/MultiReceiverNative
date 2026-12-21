# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Bounds for live inference workers; offline comparisons retain their policy."""
import contextlib
import ctypes
import sys
import threading
import time

_lock = threading.Lock()
_pending = {}
_watcher = None


def system_memory():
    if sys.platform != 'win32':
        return None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32),
                    ('total', ctypes.c_uint64), ('available', ctypes.c_uint64),
                    ('page_total', ctypes.c_uint64), ('page_available', ctypes.c_uint64),
                    ('virtual_total', ctypes.c_uint64), ('virtual_available', ctypes.c_uint64),
                    ('extended', ctypes.c_uint64)]

    state = MemoryStatus()
    state.length = ctypes.sizeof(state)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        return state.total, state.available
    return None


def check_worker_memory(required_mb=768):
    memory = system_memory()
    if memory is not None:
        total, available = memory
        reserve = max(512 * 1024**2, total // 5)
        if available < reserve + required_mb * 1024**2:
            raise RuntimeError('ニューラルボコーダを追加する空きメモリが不足しています。C/CPUの再生エンジンを選択してください。')


def _watch():
    while True:
        time.sleep(.1)
        with _lock:
            expired = [worker for worker, deadline in _pending.items() if time.monotonic() >= deadline]
            for worker in expired:
                del _pending[worker]
        for worker in expired:
            if worker.process.poll() is None:
                try:
                    worker.process.kill()
                except OSError:
                    pass


@contextlib.contextmanager
def response_deadline(worker):
    global _watcher
    timeout = getattr(worker, 'request_timeout', None)
    if timeout is None:
        yield
        return
    with _lock:
        if _watcher is None:
            _watcher = threading.Thread(target=_watch, name='live-vocoder-watch', daemon=True)
            _watcher.start()
        _pending[worker] = time.monotonic() + timeout
    try:
        yield
    finally:
        with _lock:
            _pending.pop(worker, None)
