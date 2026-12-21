# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Persistent, recording-specific keys; a CH/UC match alone never proves a key.

RecordingKeyCache keeps the records and does the lookups and saves in C (native_ui/src/key_store_cache.c
via core.native_settings); ReferenceRecordingKeyCache is the Python it matches, used without the library.
"""
import json
import os
from pathlib import Path
import tempfile
import threading

from core import native_settings, settings_files
from core.crypto.secret_key import REFERENCE as _KEY_REFERENCE

format_secret_key = _KEY_REFERENCE["format_secret_key"]
parse_secret_key = _KEY_REFERENCE["parse_secret_key"]


def _load_records(path):
    """The file's records when it is a version 1/2 cache, else {} (an unreadable file starts empty)."""
    try:
        data = settings_files.loads(Path(path).read_bytes())
        return data["records"] if data.get("version") in (1, 2) and isinstance(data.get("records"), dict) else {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


class RecordingKeyCache:
    """Keys verified for one unchanged recording (size + mtime) and its CH / UC / analysis context."""

    def __init__(self, path):
        self.path = Path(path)
        library = native_settings.library()
        if library is None:
            self._reference = ReferenceRecordingKeyCache(path)
            return
        self._reference = None
        self._library = library
        path, folder = os.fspath(self.path), os.fspath(self.path.parent)
        self._native = library.keycache_open_file(path, folder)   # read and checked in C
        if self._native is NotImplemented:   # a file only json.loads can judge
            self._native = library.keycache_open(path, folder, _load_records(self.path))

    def lookup(self, recording, frequency, user_code, stamp, *, context=None, metadata_path=None):
        """Only reuse a key for the same unchanged recording and CH/UC scope."""
        if self._reference is not None:
            return self._reference.lookup(recording, frequency, user_code, stamp, context=context,
                                          metadata_path=metadata_path)
        return self._library.keycache_lookup(self._native, recording, frequency, user_code, stamp, context,
                                             metadata_path)

    def remember(self, recording, frequency, user_code, key, stamp, *, context=None, metadata_path=None):
        """Store a verified key atomically, only if the analyzed RAW is unchanged."""
        if self._reference is not None:
            return self._reference.remember(recording, frequency, user_code, key, stamp, context=context,
                                            metadata_path=metadata_path)
        return self._library.keycache_remember(self._native, recording, frequency, user_code, key, stamp, context,
                                               metadata_path)


class ReferenceRecordingKeyCache:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.records = data["records"] if data.get("version") in (1, 2) and isinstance(data.get("records"), dict) else {}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            self.records = {}

    def _identity(self, recording):
        # Relative to the library so copying the distribution preserves hits.
        absolute = os.path.abspath(recording)
        try:
            identity = os.path.relpath(absolute, self.path.parent)
        except ValueError:  # A referenced recording can be on another Windows drive.
            identity = absolute
        return os.path.normcase(identity)

    @staticmethod
    def _stamp(recording):
        info = os.stat(recording)
        return info.st_size, info.st_mtime_ns

    @staticmethod
    def _context_current(context, metadata_path):
        if context is None:
            return True
        try:
            actual = ReferenceRecordingKeyCache._stamp(metadata_path) if metadata_path else None
        except OSError:
            actual = None
        return context.get("edu") == (list(actual) if actual else None)

    def lookup(self, recording, frequency, user_code, stamp, *, context=None, metadata_path=None):
        """Only reuse a key for the same unchanged recording and CH/UC scope."""
        try:
            if (stamp is None or self._stamp(recording) != tuple(stamp)
                    or not self._context_current(context, metadata_path)):
                return 0
            with self._lock:
                row = self.records.get(self._identity(recording), {})
                if (row.get("stamp") != list(stamp) or row.get("frequency") != frequency
                        or row.get("uc") != user_code or context is not None and row.get("context") != context):
                    return 0
                return parse_secret_key(row["key"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return 0

    def remember(self, recording, frequency, user_code, key, stamp, *, context=None, metadata_path=None):
        """Store a verified key atomically, only if the analyzed RAW is unchanged."""
        staged = None
        try:
            key = parse_secret_key(key)
            if (not key or stamp is None or self._stamp(recording) != tuple(stamp)
                    or not self._context_current(context, metadata_path)
                    or type(frequency) is not int or frequency <= 0
                    or user_code is not None and (type(user_code) is not int or not 0 <= user_code <= 511)):
                return False
            identity = self._identity(recording)
            row = dict(stamp=list(stamp), frequency=frequency, uc=user_code, key=format_secret_key(key))
            if context is not None:
                row["context"] = context
            with self._lock:
                updated = {**self.records, identity: row}
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                                 prefix=self.path.name + ".", suffix=".tmp", delete=False) as output:
                    staged = Path(output.name)
                    json.dump(dict(version=2, records=updated), output, ensure_ascii=False)
                if (self._stamp(recording) != tuple(stamp)
                        or not self._context_current(context, metadata_path)):
                    return False
                os.replace(staged, self.path)
                self.records = updated
            return True
        except (OSError, ValueError, TypeError):
            return False
        finally:
            if staged is not None:
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    pass
