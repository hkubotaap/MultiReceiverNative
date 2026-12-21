# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reading and saving the settings JSON files (config/settings.json, audio_settings.json, the key cache).

The C library (native_ui/src/settings_json.c, settings_store.c via core.native_settings) does the work by
default; the Python here is the reference it matches, used without the library. Results, bytes on disk
and exceptions are those of the code the settings modules had before (json + os.replace with retries).
"""
import json
import os
from pathlib import Path
import time

from core import native_settings

# Retry policies (settings_store.h).
RETRY_ALL = 0              # audio_settings.json: write and replace, retried on any error
RETRY_REPLACE_DENIED = 1   # config/settings.json: write once, retry the replace on PermissionError
RETRY_NONE = 2
CRLF = os.name == 'nt'     # what text-mode writes (Path.write_text) put on disk


def loads(data, *, native=True):
    """json.loads(data decoded as UTF-8), with its errors (ValueError, UnicodeDecodeError, RecursionError)."""
    library = native_settings.library() if native else None
    if library is not None:
        value = library.loads_settings(bytes(data))
        if value is not NotImplemented:
            return value
    return json.loads(bytes(data).decode('utf-8'))


def read_object(path, *, native=True):
    """The JSON object in ``path``, or {} when it is missing, unreadable or not an object."""
    try:
        value = loads(Path(path).read_bytes(), native=native)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def dumps(value, *, indent=None, sort_keys=False, crlf=False, native=True):
    """UTF-8 bytes of json.dumps(value, ensure_ascii=False, indent=..., sort_keys=...), "\\r\\n" lines when crlf."""
    library = native_settings.library() if native else None
    if library is not None:
        data = library.dumps_settings(value, indent, sort_keys, crlf)
        if data is not NotImplemented:
            return data
    text = json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=sort_keys)
    return (text.replace('\n', '\r\n') if crlf else text).encode('utf-8')


def save(path, temporary, data, *, policy, attempts=25, delay=0.02, native=True):
    """Write ``temporary`` and replace ``path`` with it, retrying as ``policy`` says; raises the last OSError."""
    library = native_settings.library() if native else None
    if library is not None:
        library.save_settings(os.fspath(path), os.fspath(temporary), bytes(data), policy, attempts, round(delay * 1000))
        return
    path, temporary = Path(path), Path(temporary)
    if policy == RETRY_ALL:
        error = None
        for _ in range(attempts):
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
                return
            except OSError as exc:
                error = exc
                time.sleep(delay)
        try:
            temporary.unlink()
        except OSError:
            pass
        raise error
    temporary.write_bytes(data)
    for attempt in range(attempts):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if policy != RETRY_REPLACE_DENIED or attempt == attempts - 1:
                raise
            time.sleep(delay)


def stamp(path, *, native=True):
    """(os.stat(path).st_size, st_mtime_ns), raising OSError as os.stat does."""
    library = native_settings.library() if native else None
    if library is not None:
        return library.file_stamp(os.fspath(path))
    info = os.stat(path)
    return info.st_size, info.st_mtime_ns
