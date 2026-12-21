# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C processing behind the existing fixed-volume and CRC controls."""
import ctypes as ct
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import numpy as np


class Counts(ct.Structure):
    _fields_ = [(name, ct.c_uint64) for name in ("written", "bad", "data")]


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest_path = folder / "library_postprocess.json"
    if os.name != "nt" or not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    name = manifest["library"]
    if manifest.get("abi") != 1 or Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid recording postprocess manifest")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Recording postprocess hash mismatch")
    dll = ct.CDLL(str(path))
    dll.library_postprocess_abi.restype = ct.c_uint32
    if dll.library_postprocess_abi() != 1:
        raise ValueError("Unsupported recording postprocess ABI")
    p, n, d = ct.c_void_p, ct.c_uint64, ct.c_double
    signatures = {
        "crc": ([p, n, p, ct.c_uint32, p, p, n, ct.POINTER(Counts)], ct.c_int),
        "measure": ([p, n, d, d, ct.POINTER(d)], ct.c_int),
        "scale": ([p, n, d, p], ct.c_int),
        "fixed_create": ([ct.c_uint32, d, d], p),
        "fixed_destroy": ([p], None),
        "fixed": ([p, p, n, d, p, ct.POINTER(d)], ct.c_int),
    }
    for suffix, (args, result) in signatures.items():
        function = getattr(dll, "library_postprocess_" + suffix)
        function.argtypes, function.restype = args, result
    return dll


def conceal(pcm, quality, mode):
    dll = library()
    if dll is None:
        return None
    if np.asarray(pcm).ndim != 1:
        return None
    rows = np.empty((len(quality), 2), np.uint8)
    for output, row in zip(rows, quality):
        ok, voice = row if row is not None else (True, [True]*4)
        if len(voice) != 4:
            return None
        output[:] = bool(ok), sum(1 << i for i, value in enumerate(voice) if value)
    source = np.ascontiguousarray(pcm, np.int16)
    scratch, output = np.empty(len(source), np.float64), np.empty_like(source)
    counts = Counts()
    result = dll.library_postprocess_crc(source.ctypes.data, len(quality), rows.ctypes.data,
        {"skip": 2, "repeat": 3}.get(mode, 1), scratch.ctypes.data, output.ctypes.data, len(output), ct.byref(counts))
    if result:
        raise ValueError("Invalid native CRC processing input")
    return output[:counts.written], (counts.bad, counts.data)


def measure(source, target, limit):
    dll = library()
    if dll is None:
        return None
    source = np.ascontiguousarray(source, np.float64)
    if source.ndim != 1:
        return None
    value = ct.c_double()
    if dll.library_postprocess_measure(source.ctypes.data, len(source), target, limit, ct.byref(value)):
        raise ValueError("Invalid native fixed-volume input")
    return value.value


def scale(source, gain):
    dll = library()
    if dll is None:
        return None
    source = np.ascontiguousarray(source, np.float64)
    if source.ndim != 1:
        return None
    output = np.empty(len(source), np.int16)
    if dll.library_postprocess_scale(source.ctypes.data, len(source), gain, output.ctypes.data):
        raise ValueError("Invalid native fixed-volume scale input")
    return output


class FixedVolume:
    def __init__(self, dll, rate, minimum_seconds, ramp_seconds):
        self.dll, self.handle = dll, None
        self.handle = dll.library_postprocess_fixed_create(rate, minimum_seconds, ramp_seconds)
        if not self.handle:
            raise ValueError("Cannot create native fixed-volume state")
        self.gain = 1.0

    def process(self, pcm, volume):
        source = np.ascontiguousarray(pcm, np.int16)
        if source.ndim != 1:
            raise ValueError("Expected mono fixed-volume PCM")
        output, gain = np.empty_like(source), ct.c_double()
        if self.dll.library_postprocess_fixed(self.handle, source.ctypes.data, len(source), volume,
                                               output.ctypes.data, ct.byref(gain)):
            raise ValueError("Invalid native fixed-volume stream input")
        self.gain = gain.value
        return output

    def close(self):
        if self.handle:
            self.dll.library_postprocess_fixed_destroy(self.handle)
            self.handle = None

    def __del__(self):
        self.close()


def fixed_volume(rate, minimum_seconds, ramp_seconds):
    dll = library()
    return FixedVolume(dll, rate, minimum_seconds, ramp_seconds) if dll is not None else None
