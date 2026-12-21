# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native RAW reader and ordinary-playback EDU quality adapter; no UI policy."""
import ctypes as ct
from collections.abc import Sequence
import operator
import errno
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path


class RawInfo(ct.Structure):
    _fields_ = [("frequency", ct.c_int64), ("frames", ct.c_uint64), ("blocks", ct.c_uint32),
                ("secret", ct.c_int32), ("csm", ct.c_char * 16)]


class PackedFrames(Sequence):
    """Immutable byte owner; contiguous slices share storage, diagnostics iterate normally.

    Individual frame/block lists are constructed only when inspected. The native
    decoder borrows a pointer while a ctypes owner keeps the captured bytes alive.
    """
    __slots__ = ("_data", "blocks_per_frame", "_first", "_count")

    def __setattr__(self, name, value):
        if hasattr(self, name):
            raise AttributeError("Packed recording storage is immutable")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        raise AttributeError("Packed recording storage is immutable")

    def __init__(self, data, blocks_per_frame, first=0, count=None):
        data = bytes(data)
        if not isinstance(blocks_per_frame, int) or blocks_per_frame < 1:
            raise ValueError("Invalid packed recording layout")
        available = len(data) // (blocks_per_frame * 9)
        first = operator.index(first)
        count = available-first if count is None else operator.index(count)
        if first < 0 or count < 0 or first+count > available:
            raise ValueError("Packed recording slice is out of bounds")
        self._data, self.blocks_per_frame, self._first, self._count = data, blocks_per_frame, first, count

    def __len__(self):
        return self._count

    def __getitem__(self, index):
        if isinstance(index, slice):
            first, last, step = index.indices(self._count)
            if step == 1:
                return PackedFrames(self._data, self.blocks_per_frame, self._first+first, max(0, last-first))
            return [self[i] for i in range(first, last, step)]
        index = operator.index(index)
        if index < 0:
            index += self._count
        if not 0 <= index < self._count:
            raise IndexError("Recording frame index out of range")
        start = (self._first+index)*self.blocks_per_frame*9
        return [self._data[start+i*9:start+i*9+9] for i in range(self.blocks_per_frame)]

    def __eq__(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))

    def native_buffer(self):
        owner = ct.c_char_p(self._data)
        address = ct.cast(owner, ct.c_void_p).value + self._first*self.blocks_per_frame*9
        return owner, ct.c_void_p(address), self._count*self.blocks_per_frame


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest_path = folder / "recording_io.json"
    if os.name != "nt" or not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    name = manifest["library"]
    if manifest.get("abi") != 1 or Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid recording I/O manifest")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Recording I/O hash mismatch")
    dll = ct.CDLL(str(path), use_errno=True)
    dll.recording_io_abi.restype = ct.c_uint32
    if dll.recording_io_abi() != 1:
        raise ValueError("Unsupported recording I/O ABI")
    dll.recording_io_open.argtypes = [ct.c_wchar_p, ct.POINTER(RawInfo), ct.POINTER(ct.c_int), ct.POINTER(ct.c_int)]
    dll.recording_io_open.restype = ct.c_void_p
    dll.recording_io_copy.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_uint64]
    dll.recording_io_copy.restype = ct.c_int
    dll.recording_io_data.argtypes = [ct.c_void_p, ct.POINTER(ct.c_uint64)]
    dll.recording_io_data.restype = ct.c_void_p
    dll.recording_io_close.argtypes = [ct.c_void_p]
    dll.recording_io_close.restype = None
    dll.recording_io_quality.argtypes = [ct.c_wchar_p, ct.c_uint64, ct.c_void_p, ct.c_uint64, ct.POINTER(ct.c_uint64)]
    dll.recording_io_quality.restype = ct.c_int
    return dll


def read_raw(path, *, compact=False):
    dll = library()
    if dll is None:
        return None
    info, status, error_number = RawInfo(), ct.c_int(), ct.c_int()
    handle = dll.recording_io_open(str(path), ct.byref(info), ct.byref(status), ct.byref(error_number))
    if not handle:
        if status.value == -2:
            from core.protocol.voice_codec import UnsupportedVoiceCodecError, RALCWI_RECORDING_MESSAGE
            raise UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE)
        if status.value == -3:
            code = error_number.value or errno.EIO
            raise OSError(code, os.strerror(code), str(path))
        if status.value == -4:
            raise MemoryError("Cannot capture recording bytes")
        raise ValueError("Invalid T98RAW header or layout")
    try:
        size = info.frames * info.blocks * 9
        captured = ct.c_uint64()
        pointer = dll.recording_io_data(handle, ct.byref(captured))
        if captured.value != size or (size and not pointer):
            raise RuntimeError("Invalid native recording snapshot")
        body = ct.string_at(pointer, size) if size else b""
    finally:
        dll.recording_io_close(handle)
    stride = info.blocks * 9
    frames = (PackedFrames(body, info.blocks) if compact else
              [[body[start + i*9:start + i*9+9] for i in range(info.blocks)]
               for start in range(0, len(body), stride)])
    return (info.frequency, frames, info.csm.decode("utf-8", "ignore").strip(),
            None if info.secret < 0 else bool(info.secret))


def frame_quality(path, count):
    """(adapter used, existing quality representation)."""
    dll = library()
    if dll is None:
        return False, None
    if count < 0:
        return True, None
    output = (ct.c_uint8 * (count * 2))()
    known = ct.c_uint64()
    if dll.recording_io_quality(str(path), count, output, len(output), ct.byref(known)):
        raise ValueError("Invalid native recording quality input")
    if not known.value:
        return True, None
    rows = [(bool(output[i*2]), [bool(output[i*2+1] & (1 << b)) for b in range(4)]) for i in range(known.value)]
    return True, rows + [None] * (count-known.value)
