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
"""Opt-in recording of the controller's traffic, to replay it against another implementation (the C++ controller).

With ``STD_T98_STREAM_RECORD=<file>`` the controller process appends every status packet the services send it, every
request the window sends, and every status / frame / eye packet it sends the window. Without the variable ``record`` does
nothing. The file starts with ``MAGIC`` and holds records ``<d seconds since the start><B kind><I length>`` + data.
"""
import os
import struct
import threading
import time

MAGIC = b"T98STRM1\n"
SERVICE_STATUS = 1   # a StatusPacket payload as a service sent it (ipc.message_schema)
UI_REQUEST = 2       # a window request, JSON text
UI_STATUS = 3        # the status JSON sent to the window
UI_SNAPSHOT = 4      # a display frame (core.ui.controller.encode_snapshot) sent to the window
UI_EYE = 5           # an eye-pattern packet body
KINDS = {SERVICE_STATUS: "service", UI_REQUEST: "request", UI_STATUS: "status", UI_SNAPSHOT: "snapshot", UI_EYE: "eye"}
_RECORD = struct.Struct("<dBI")

_lock = threading.Lock()
_file = None
_started = 0.0
_opened = False


def _open():
    global _file, _started, _opened
    _opened = True
    path = os.environ.get("STD_T98_STREAM_RECORD")
    if not path:
        return
    try:
        _file = open(path, "wb")
        _file.write(MAGIC)
        _started = time.monotonic()
    except OSError:
        _file = None


def record(kind, data):
    """Append one record (nothing happens unless STD_T98_STREAM_RECORD is set)."""
    if _file is None and _opened:
        return
    with _lock:
        if not _opened:
            _open()
        if _file is None:
            return
        try:
            _file.write(_RECORD.pack(time.monotonic() - _started, kind, len(data)))
            _file.write(data)
            _file.flush()
        except (OSError, ValueError):
            pass


def read_records(path):
    """Yield (seconds, kind, data) of a recording."""
    with open(path, "rb") as handle:
        if handle.read(len(MAGIC)) != MAGIC:
            raise ValueError("not a controller stream recording")
        while True:
            head = handle.read(_RECORD.size)
            if len(head) < _RECORD.size:
                return
            seconds, kind, length = _RECORD.unpack(head)
            data = handle.read(length)
            if len(data) < length:
                return
            yield seconds, kind, data
