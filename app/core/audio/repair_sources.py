# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Repair source stamps and PCM RIFF metadata in C; unsupported formats retain wave semantics."""
import ctypes as ct
import os
from core.audio.listening_dsp import library
_EPOCH=116444736000000000


def source_stamps(paths):
    dll=library()
    if dll is not None and hasattr(dll,'listening_dsp_repair_source_stamps') and len(paths)<=0xffffffff:
        names=[os.fspath(path) for path in paths]
        if all(isinstance(path,str) and '\0' not in path for path in names):
            inputs=(ct.c_wchar_p*len(paths))(*(os.path.abspath(path) for path in names))
            stamps=(ct.c_uint64*(len(paths)*2))()
            if not dll.listening_dsp_repair_source_stamps(inputs,len(paths),stamps):
                return [(stamps[i*2],(stamps[i*2+1]-_EPOCH)*100) for i in range(len(paths))]
    # Metadata reads are read-only. Re-run the original stat path on unsupported
    # inputs/errors to preserve Path.stat's exception type and filename order.
    return [(path.stat().st_size,path.stat().st_mtime_ns) for path in paths]


def wave_frames(path):
    dll=library();name=os.fspath(path)
    if (dll is None or not hasattr(dll,'listening_dsp_repair_wave_frames')
            or not isinstance(name,str) or '\0' in name):return None
    frames,error=ct.c_uint64(),ct.c_uint32()
    result=dll.listening_dsp_repair_wave_frames(os.path.abspath(name),ct.byref(frames),ct.byref(error))
    if result<0:
        exc=ct.WinError(error.value);exc.filename=os.path.abspath(name);raise exc
    return frames.value if result==0 else None


class SourceSnapshot:
    """Own source-change evidence from repair setup through publication/abort."""
    def __init__(self, paths):
        self.handle = None
        self.closed = False
        self._values = None
        self.paths = tuple(paths)
        self.dll = library()
        self.inputs = None
        if len(self.paths) == 3 and self.dll is not None and hasattr(self.dll, "listening_dsp_repair_snapshot_create"):
            names = [os.fspath(path) for path in self.paths]
            if all(isinstance(name, str) and "\0" not in name for name in names):
                self.inputs = (ct.c_wchar_p * 3)(*(os.path.abspath(name) for name in names))
                error = ct.c_uint32()
                self.handle = self.dll.listening_dsp_repair_snapshot_create(self.inputs, ct.byref(error))
                if self.handle:
                    address = self.dll.listening_dsp_repair_snapshot_values(self.handle)
                    if not address:
                        self.close()
                        raise RuntimeError("Missing native repair source snapshot")
                    self._values = (ct.c_uint64 * 6).from_address(address)
                    return
                if error.value == 8:
                    raise MemoryError("Native repair source snapshot allocation failed")
        # Read-only retry preserves stat exception types, filenames and order.
        self.before = source_stamps(self.paths)

    def check(self):
        if self.closed:
            raise ValueError("Repair source snapshot is closed")
        if self.handle:
            error = ct.c_uint32()
            result = self.dll.listening_dsp_repair_snapshot_check(self.handle, self.inputs, ct.byref(error))
            if result >= 0:
                changed = bool(result)
            else:
                current = source_stamps(self.paths)
                before = [(self._values[i*2], (self._values[i*2+1]-_EPOCH)*100) for i in range(3)]
                changed = before != current
        else:
            changed = self.before != source_stamps(self.paths)
        if changed:
            raise ValueError("Recording changed during key restoration")

    def close(self):
        handle = getattr(self, "handle", None)
        self.handle = None
        self._values = None
        self.closed = True
        if handle:
            self.dll.listening_dsp_repair_snapshot_destroy(handle)

    def __enter__(self):
        if self.closed:
            raise ValueError("Repair source snapshot is closed")
        return self

    def __exit__(self, *_):
        self.close()

    def __del__(self):
        self.close()
