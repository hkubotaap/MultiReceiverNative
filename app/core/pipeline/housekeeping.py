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
"""Leftovers the receiver tidies up at each start (受信開始), in the background.

- ``<data>/.pending/<call>/``: a filtered call (minimum length / CRC) is written
  here and moved into raw/edu/rec when it passes. A receiver killed mid-call
  leaves the folder behind; ones older than a day go to the recycle bin.
- ``%TEMP%/std-t98-iq-idle-<pid>.cf32`` (the RF backend's placeholder for the
  IQ capture sink, now removed by the backend itself) and
  ``%TEMP%/std-t98-audio-stop-*/`` (the stop marker of one session): removed
  once their process is gone (older than an hour).
- The diagnostic logs in %TEMP% grow without end; one larger than LOG_MAX_BYTES
  keeps only its last LOG_KEEP_BYTES (whole lines).
"""
import os
import shutil
import tempfile
import time
from pathlib import Path

PENDING_MAX_AGE = 24 * 3600
TEMP_MAX_AGE = 3600
LOG_MAX_BYTES = 4 << 20
LOG_KEEP_BYTES = 1 << 20
TEMP_LOGS = ("std-t98-audio-health.log", "std-t98-stalls.log", "std-t98-flywheel.log",
             "std-t98-key-tool-stalls.log", "std-t98-gui.log")


def trim_log(path, max_bytes=LOG_MAX_BYTES, keep_bytes=LOG_KEEP_BYTES):
    """Keep the last ``keep_bytes`` (from a line start) of a log over ``max_bytes``.
    A log held open by a running process is left alone. Returns True if trimmed."""
    path = Path(path)
    try:
        if path.stat().st_size <= max_bytes:
            return False
        with open(path, "rb") as stream:
            stream.seek(-keep_bytes, os.SEEK_END)
            tail = stream.read()
        newline = tail.find(b"\n")
        tail = tail[newline + 1:] if newline >= 0 else tail
        temporary = path.with_name(path.name + ".trim")
        temporary.write_bytes(tail)
        os.replace(temporary, path)
        return True
    except OSError:
        try:
            path.with_name(path.name + ".trim").unlink()
        except OSError:
            pass
        return False


def _recycle(paths):
    try:
        from core.audio.data_cleanup import _shell_recycle
        if os.name == "nt":
            return _shell_recycle(paths) == 0
    except Exception:
        pass
    for path in paths:
        shutil.rmtree(path, ignore_errors=True)
    return True


def clean_pending(data_dir, now=None, max_age=PENDING_MAX_AGE):
    """Recycle .pending call folders untouched for ``max_age``. Returns how many."""
    now = time.time() if now is None else now
    folder = Path(data_dir) / ".pending"
    try:
        stale = [entry.path for entry in os.scandir(folder) if entry.is_dir(follow_symlinks=False)
                 and now - _newest(entry.path) > max_age]
    except OSError:
        return 0
    if stale and _recycle(stale):
        return len(stale)
    return 0


def _newest(folder):
    newest = os.path.getmtime(folder)
    for entry in os.scandir(folder):
        try:
            newest = max(newest, entry.stat().st_mtime)
        except OSError:
            pass
    return newest


def clean_temp(temp_dir=None, now=None, max_age=TEMP_MAX_AGE):
    """Remove old idle-capture files and session stop folders; trim the logs.
    Returns (removed, trimmed)."""
    temp_dir = Path(temp_dir or tempfile.gettempdir())
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(os.scandir(temp_dir))
    except OSError:
        entries = []
    for entry in entries:
        name = entry.name
        try:
            old = now - entry.stat().st_mtime > max_age
        except OSError:
            continue
        if not old:
            continue
        try:
            if name.startswith("std-t98-iq-idle-") and name.endswith(".cf32") and entry.is_file():
                os.unlink(entry.path)
                removed += 1
            elif name.startswith("std-t98-audio-stop-") and entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
                removed += 1
        except OSError:
            continue   # still in use by a running session
    trimmed = sum(trim_log(temp_dir / name) for name in TEMP_LOGS)
    return removed, trimmed


def tidy(data_dir=None):
    """Everything above; never raises (a start must not fail over housekeeping)."""
    result = {}
    try:
        result["temp"] = clean_temp()
    except Exception as exc:   # pragma: no cover - defensive
        result["temp_error"] = str(exc)
    if data_dir:
        try:
            result["pending"] = clean_pending(data_dir)
        except Exception as exc:   # pragma: no cover - defensive
            result["pending_error"] = str(exc)
    return result
