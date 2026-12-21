# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The RALCWI test codec library (encoder + test synthesis), bundled at app/vendor/ralcwi.

Synced from D:/ai/ralcwi/impl by its tools/sync_to_app.py (C port _ralcwic.dll plus the Python reference,
data ralcwi_v1.npz). STD_T98_RALCWI_PATH overrides the location. RALCWI_BACKEND=python selects the Python reference instead of the C port.
"""
import importlib
import os
import sys

_APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED_PATH = os.path.join(_APP, "vendor")
_module = None
_load_error = None


def _search_path():
    override = os.environ.get("STD_T98_RALCWI_PATH")
    if override:
        return override
    return BUNDLED_PATH


def load():
    """The ralcwi package, or None (load_error() says why)."""
    global _module, _load_error
    if _module is None and _load_error is None:
        path = _search_path()
        # First on sys.path even when the directory is already there (vendor/ also holds ambe2).
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
        try:
            _module = importlib.import_module("ralcwi")
        except ImportError as exc:
            _load_error = f"{type(exc).__name__}: {exc}"
    return _module


_playback = None
_playback_error = None


def load_playback():
    """The ralcwi_v5L fork (app/vendor/ralcwi_v5L) used by the 符合表(v5L) playback engine, or None.

    Same API as ralcwi plus partial voicing (voicing-bit-0 subframes with a voiced pitch code get the table's
    partial_voicing_mix of harmonics). Its own DLL name (_ralcwi_v5Lc.dll) so both libraries can be loaded.
    """
    global _playback, _playback_error
    if _playback is None and _playback_error is None:
        path = _search_path()
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
        try:
            _playback = importlib.import_module("ralcwi_v5L")
        except ImportError as exc:
            _playback_error = f"{type(exc).__name__}: {exc}"
    return _playback


def require_playback():
    module = load_playback()
    if module is None:
        raise ImportError(f"RALCWI再生ライブラリ(ralcwi_v5L)を読み込めません: {_playback_error}")
    return module


def require():
    module = load()
    if module is None:
        raise ImportError(f"RALCWIライブラリを読み込めません: {_load_error}")
    return module


def load_error():
    load()
    return _load_error


def backend():
    """"c" for the C port, "python" for the reference, None if unavailable."""
    module = load()
    return module.backend() if module is not None else None
