# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C output engine behind the existing recording library's SeekPlayer API."""
import ctypes as ct
from functools import lru_cache
import hashlib
import json
from pathlib import Path

import numpy as np


class Status(ct.Structure):
    _fields_ = [("position", ct.c_uint64), ("length", ct.c_uint64),
                ("filled", ct.c_uint64), ("token", ct.c_uint64),
                ("rate", ct.c_uint), ("playing", ct.c_int),
                ("finished", ct.c_int), ("streaming", ct.c_int),
                ("first_callback", ct.c_double), ("first_audio", ct.c_double)]


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest = json.loads((folder / "library_audio.json").read_text(encoding="utf-8"))
    name = manifest["library"]
    if Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid library audio filename")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Library audio hash mismatch")
    dll = ct.CDLL(str(path))
    dll.library_audio_abi.restype = ct.c_uint
    if dll.library_audio_abi() != 1:
        raise RuntimeError("Unsupported library audio ABI")
    signatures = {
        "create": ([ct.c_wchar_p], ct.c_void_p),
        "destroy": ([ct.c_void_p], None),
        "error": ([ct.c_void_p, ct.c_int], ct.c_char_p),
        "status": ([ct.c_void_p, ct.POINTER(Status)], ct.c_int),
        "load": ([ct.c_void_p, ct.c_void_p, ct.c_uint64, ct.c_uint64, ct.c_uint, ct.c_int], ct.c_int),
        "append": ([ct.c_void_p, ct.c_void_p, ct.c_uint64, ct.c_uint64], ct.c_int),
        "finish": ([ct.c_void_p, ct.c_uint64], ct.c_int),
        "volume": ([ct.c_void_p, ct.c_double], ct.c_int),
        "seek": ([ct.c_void_p, ct.c_uint64], ct.c_int),
        "pause": ([ct.c_void_p], ct.c_int),
        "stop": ([ct.c_void_p], ct.c_int),
        "play": ([ct.c_void_p, ct.c_int, ct.c_int, ct.c_double, ct.c_ulong], ct.c_int),
        "callback": ([ct.c_void_p, ct.c_void_p, ct.c_ulong, ct.c_void_p, ct.c_ulong, ct.c_void_p], ct.c_int),
    }
    for suffix, (arguments, result) in signatures.items():
        function = getattr(dll, "library_audio_" + suffix)
        function.argtypes, function.restype = arguments, result
    if hasattr(dll,"library_audio_writer_create"):
        dll.library_audio_writer_create.argtypes=[ct.c_wchar_p,ct.c_int,ct.c_double,ct.c_ulong,ct.c_ulong,ct.POINTER(ct.c_int)]
        dll.library_audio_writer_create.restype=ct.c_void_p
        dll.library_audio_writer_write.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64]
        dll.library_audio_writer_write.restype=ct.c_int
        dll.library_audio_writer_destroy.argtypes=[ct.c_void_p]
        dll.library_audio_writer_destroy.restype=None
    if hasattr(dll,"library_audio_write_transition"):
        dll.library_audio_write_state_size.argtypes=[]
        dll.library_audio_write_state_size.restype=ct.c_uint
        dll.library_audio_write_transition.argtypes=[ct.c_void_p,ct.c_int,ct.c_uint64,ct.c_int,
            ct.c_int64,ct.c_double,ct.c_double,ct.POINTER(ct.c_uint32),ct.POINTER(ct.c_double)]
        dll.library_audio_write_transition.restype=ct.c_int
    if hasattr(dll,"library_audio_retry_create"):
        dll.library_audio_retry_create.argtypes=[]
        dll.library_audio_retry_create.restype=ct.c_void_p
        dll.library_audio_retry_destroy.argtypes=[ct.c_void_p]
        dll.library_audio_retry_destroy.restype=None
        for suffix in ("signal","reset"):
            f=getattr(dll,"library_audio_retry_"+suffix);f.argtypes=[ct.c_void_p];f.restype=ct.c_int
        dll.library_audio_retry_wait.argtypes=[ct.c_void_p,ct.c_ulong]
        dll.library_audio_retry_wait.restype=ct.c_int
    if hasattr(dll,"library_audio_loop_create"):
        dll.library_audio_loop_event_size.argtypes=[];dll.library_audio_loop_event_size.restype=ct.c_uint
        dll.library_audio_loop_create.argtypes=[ct.c_wchar_p,ct.c_int,ct.c_double,ct.c_ulong,ct.c_ulong,
                                              ct.c_ulong,ct.c_int64,ct.c_void_p]
        dll.library_audio_loop_create.restype=ct.c_void_p
        dll.library_audio_loop_submit.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64]
        dll.library_audio_loop_submit.restype=ct.c_int
        dll.library_audio_loop_configure.argtypes=[ct.c_void_p,ct.c_int,ct.c_double,ct.c_ulong,ct.c_ulong]
        dll.library_audio_loop_configure.restype=ct.c_int
        dll.library_audio_loop_next.argtypes=[ct.c_void_p,ct.c_void_p];dll.library_audio_loop_next.restype=ct.c_int
        for suffix in ("ack","interrupt","stop","destroy"):
            f=getattr(dll,"library_audio_loop_"+suffix);f.argtypes=[ct.c_void_p];f.restype=None
    return dll


class NativeOutput:
    def __init__(self, sounddevice):
        self.handle = None
        self.dll = library()
        self.sounddevice = sounddevice
        self.handle = self.dll.library_audio_create(str(sounddevice._libname))
        if not self.handle:
            raise RuntimeError("Cannot initialize native PortAudio output")
        self.token = 0

    def check(self, code):
        if code:
            message = self.dll.library_audio_error(self.handle, code)
            raise RuntimeError(message.decode("utf-8", "replace"))

    def load(self, pcm, rate, length, streaming):
        pcm = np.ascontiguousarray(pcm, dtype=np.int16)
        if pcm.ndim != 1:
            raise ValueError("Mono PCM required")
        self.check(self.dll.library_audio_load(self.handle, pcm.ctypes.data, len(pcm), length, rate, streaming))
        self.token = self.status().token

    def append(self, pcm):
        pcm = np.ascontiguousarray(pcm, dtype=np.int16)
        self.check(self.dll.library_audio_append(self.handle, pcm.ctypes.data, len(pcm), self.token))

    def finish(self):
        self.check(self.dll.library_audio_finish(self.handle, self.token))

    def status(self):
        value = Status()
        self.check(self.dll.library_audio_status(self.handle, ct.byref(value)))
        return value

    def play(self, device, restart):
        settings = self.sounddevice.default
        if settings.extra_settings[1] is not None:
            raise RuntimeError("Host-specific output settings require the existing output adapter")
        device = settings.device[1] if device is None else device
        latency = settings.latency[1]
        latency = -2.0 if latency == "low" else -1.0 if latency == "high" else float(latency)
        flags = (int(bool(settings.clip_off)) | (2 if settings.dither_off else 0)
                 | (8 if settings.prime_output_buffers_using_stream_callback else 0))
        self.check(self.dll.library_audio_play(self.handle, int(device), restart, latency, flags))

    def volume(self, value):
        self.check(self.dll.library_audio_volume(self.handle, value))

    def seek(self, position):
        self.check(self.dll.library_audio_seek(self.handle, position))

    def pause(self):
        self.check(self.dll.library_audio_pause(self.handle))

    def stop(self):
        self.check(self.dll.library_audio_stop(self.handle))
        self.token = self.status().token

    def close(self):
        if self.handle:
            self.dll.library_audio_destroy(self.handle)
            self.handle = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
