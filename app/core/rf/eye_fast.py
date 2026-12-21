# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Optional standalone C eye calculator; independent of the live DSP DLL."""
import ctypes
from pathlib import Path
import sys
import threading

import numpy as np

PROFILE = 'eye-v1:96:64:32:144:2:4.5:0.8:315:2:8'
SETTINGS = (96, 64, 2.0, 4.5, 32, 144, 0.8, 315.0, 2.0, 8)
LIBRARY = Path(__file__).with_name('eye_native')/('eye_pattern.dll' if sys.platform == 'win32' else 'libeye_pattern.so')
_lib = None
_error = None
_lock = threading.Lock()


class _Result(ctypes.Structure):
    _fields_ = [('opening', ctypes.c_double), ('spread', ctypes.c_double),
                ('offset_hz', ctypes.c_double), ('symbols', ctypes.c_int)]


def _load():
    global _lib, _error
    if _lib is not None or _error is not None:
        return _lib
    with _lock:
        if _lib is not None or _error is not None:
            return _lib
        try:
            lib = ctypes.CDLL(str(LIBRARY))
            lib.eye_profile.restype = ctypes.c_char_p
            if lib.eye_abi_version() != 1 or lib.eye_result_size() != ctypes.sizeof(_Result):
                raise OSError('アイパターンDLLのABIが一致しません')
            if lib.eye_profile().decode('ascii') != PROFILE:
                raise OSError('アイパターンDLLの計算条件が一致しません')
            lib.eye_render.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.c_double,
                                       ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.POINTER(_Result)]
            lib.eye_render.restype = ctypes.c_int
            _lib = lib
        except (OSError, AttributeError, ValueError) as exc:
            _error = f'{type(exc).__name__}: {exc}'
    return _lib


def available():
    return _load() is not None


def load_error():
    _load()
    return _error


def eye_image(samples, sps):
    lib = _load()
    if lib is None:
        raise OSError(_error)
    x = np.ascontiguousarray(samples, dtype=np.float64)
    if x.ndim != 1 or len(x) > 10000000:
        raise ValueError('アイパターン入力は1次元の波形が必要です')
    image = np.zeros((64, 96), np.uint8)
    result = _Result()
    rc = lib.eye_render(x.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), len(x), float(sps),
                         image.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)), image.size, ctypes.byref(result))
    if rc == -2:
        raise MemoryError('アイパターン用のメモリを確保できません')
    if rc < 0:
        raise ValueError('アイパターンの入力またはシンボル周期が不正です')
    if not rc:
        return None
    return dict(image=image, opening=result.opening, spread=result.spread,
                offset_hz=result.offset_hz, symbols=result.symbols)
