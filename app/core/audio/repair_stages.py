# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Own private repair stages and preserve a backup when rollback fails."""
import ctypes as ct
import os
from pathlib import Path
import tempfile
from core.audio.listening_dsp import library


class StageFiles:
    def __init__(self):
        self.handle = None
        self.files = set()
        self.closed = False
        self.dll = library()
        if self.dll is not None and hasattr(self.dll, "listening_dsp_repair_stages_create"):
            self.handle = self.dll.listening_dsp_repair_stages_create()
            if not self.handle:
                raise MemoryError("Native repair stage allocation failed")

    def stage(self, path):
        if self.closed:
            raise ValueError("Repair stages are closed")
        path = Path(path)
        directory = os.path.abspath(path.parent)
        # GetTempFileNameW has a MAX_PATH directory limit. Select reference
        # before creation; never retry a failed native mutation on another backend.
        if self.handle and len(directory) <= 246 and "\0" not in directory and "\0" not in path.name:
            error = ct.c_uint32()
            name = self.dll.listening_dsp_repair_stages_add(self.handle, directory, path.name[:3] or "t98", ct.byref(error))
            if name is None:
                exc = ct.WinError(error.value)
                exc.filename = directory
                raise exc
            return Path(name)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
            name = Path(stream.name)
        self.files.add(name)
        return name

    def discard(self, path):
        if self.closed:
            raise ValueError("Repair stages are closed")
        if self.handle:
            self.dll.listening_dsp_repair_stages_keep(self.handle, os.path.abspath(path))
        self.files.discard(path)

    def close(self):
        handle = getattr(self, "handle", None)
        self.handle = None
        self.closed = True
        if handle:
            self.dll.listening_dsp_repair_stages_destroy(handle)
        for path in getattr(self, "files", ()):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # Keep cleanup failures from hiding the original repair error.
        files = getattr(self, "files", None)
        if files is not None:
            files.clear()

    def __enter__(self):
        if self.closed:
            raise ValueError("Repair stages are closed")
        return self

    def __exit__(self, *_):
        self.close()

    def __del__(self):
        self.close()
