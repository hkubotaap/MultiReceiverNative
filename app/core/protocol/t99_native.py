# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""core.protocol.t99 / tokuder_fec on the C library (native_ui/src/t99_core.c, in protocol_core).

Same names and results as the Python modules, which stay as the reference: ``parse``, ``CallInfo``
and ``frames_to_info48`` here call C. ``available()`` is False when protocol_core has no t99_*
functions (an older build); callers then use the Python modules.
"""
import ctypes
import json
from pathlib import Path

import numpy as np

from core.protocol import t102
from core.protocol import t99 as reference
from core.protocol.t99 import (CODEC_TOKUDER, EMERGENCY_LABELS, KIND_GROUP, KIND_INDIVIDUAL, MESSAGE_NAMES,  # noqa: F401
                               SLOTS, bits_value, device_id, frame_bits)

_NATIVE = Path(__file__).resolve().parents[1] / "native"
_u8 = ctypes.c_uint8


class _Frame(ctypes.Structure):
    _fields_ = [("f", ctypes.c_int), ("m", ctypes.c_int), ("o", ctypes.c_int), ("d", ctypes.c_int),
                ("p", ctypes.c_int), ("parity_ok", ctypes.c_int), ("valid", ctypes.c_int),
                ("voice", ctypes.c_int), ("control_only", ctypes.c_int), ("sacch_present", ctypes.c_int),
                ("sacch_crc_ok", ctypes.c_int), ("sacch_errors", ctypes.c_int), ("sacch_bits", _u8 * 26),
                ("tch_mask", ctypes.c_int), ("tch", (_u8 * 72) * 4), ("facch_count", ctypes.c_int),
                ("facch_crc_ok", ctypes.c_int * 2), ("facch_errors", ctypes.c_int * 2),
                ("facch_bits", (_u8 * 80) * 2)]


class _Info(ctypes.Structure):
    _fields_ = [("source", ctypes.c_char * 16), ("destination", ctypes.c_char * 40), ("name", ctypes.c_char * 48),
                ("kind", ctypes.c_int), ("group", ctypes.c_int), ("emergency", ctypes.c_int),
                ("codec", ctypes.c_int), ("last_message", ctypes.c_int), ("ended", ctypes.c_int)]


_library = []


def library():
    """protocol_core with the t99_* functions, or None."""
    if not _library:
        lib = None
        try:
            manifest = _NATIVE / "protocol_core.json"
            lib = ctypes.CDLL(str(_NATIVE / json.loads(manifest.read_text(encoding="utf-8"))["library"]))
            if not hasattr(lib, "t99_parse"):
                lib = None
            else:
                vp = ctypes.c_void_p
                lib.t99_parse.argtypes = [vp, vp]
                lib.t99_crc32.argtypes = [vp, ctypes.c_int]
                lib.t99_crc32.restype = ctypes.c_uint32
                lib.t99_call_new.restype = vp
                lib.t99_call_free.argtypes = [vp]
                lib.t99_call_sacch.argtypes = [vp, ctypes.c_int, vp, ctypes.c_int, ctypes.c_double]
                lib.t99_call_message.argtypes = [vp, vp, ctypes.c_int, ctypes.c_double]
                lib.t99_call_frame.argtypes = [vp, vp, ctypes.c_double]
                lib.t99_call_info.argtypes = [vp, vp]
                lib.t99_call_set_ended.argtypes = [vp, ctypes.c_int]
                lib.t99_tch_info48.argtypes = [vp, ctypes.c_int, vp, vp]
                lib.t99_tch_info48_soft.argtypes = [vp, ctypes.c_int, vp, vp]
        except (OSError, ValueError, KeyError):
            lib = None
        _library.append(lib)
    return _library[0]


def available() -> bool:
    return library() is not None


def _ptr(array):
    return array.ctypes.data


def crc32(data: bytes) -> int:
    buffer = (_u8 * len(data)).from_buffer_copy(data)
    return library().t99_crc32(ctypes.addressof(buffer), len(data))


def parse(bits) -> reference.Frame:
    """One dewhitened 384-bit frame (SW first), as t99.parse."""
    bits = np.ascontiguousarray(bits, np.uint8)
    if bits.shape != (reference.FRAME_BITS,):
        raise ValueError("STD-T99のフレームは384 bitです")
    raw = _Frame()
    library().t99_parse(_ptr(bits), ctypes.addressof(raw))
    rich = t102.Rich(F=raw.f, M=raw.m, O=raw.o, D=raw.d, P=raw.p, parity_ok=bool(raw.parity_ok))
    frame = reference.Frame(rich, None, [None] * SLOTS, [])
    frame._raw = raw
    if raw.sacch_present:
        frame.sacch = t102.Coded(tuple(raw.sacch_bits), raw.sacch_errors, bool(raw.sacch_crc_ok))
    for slot in range(SLOTS):
        if raw.tch_mask >> slot & 1:
            frame.tch[slot] = np.frombuffer(bytes(raw.tch[slot]), np.uint8).copy()
    for index in range(raw.facch_count):
        frame.facch.append(t102.Coded(tuple(raw.facch_bits[index]), raw.facch_errors[index],
                                      bool(raw.facch_crc_ok[index])))
    return frame


class CallInfo:
    """t99.CallInfo with its state in C."""

    def __init__(self):
        self._lib = library()
        self._call = self._lib.t99_call_new()
        if not self._call:
            raise MemoryError("T99の通話状態を確保できません")

    def __del__(self):
        call, self._call = getattr(self, "_call", None), None
        if call:
            self._lib.t99_call_free(call)

    def _info(self) -> _Info:
        info = _Info()
        self._lib.t99_call_info(self._call, ctypes.addressof(info))
        return info

    def sacch(self, coded, mode, now=0.0):
        if coded is None or not coded.crc_ok:
            self._lib.t99_call_sacch(self._call, 0, None, mode, now)
            return
        bits = np.ascontiguousarray(coded.bits, np.uint8)
        self._lib.t99_call_sacch(self._call, 1, _ptr(bits), mode, now)

    def facch(self, coded, now=0.0):
        if coded is not None and coded.crc_ok:
            self.message(coded.bits, now)

    def message(self, bits, now=0.0):
        bits = np.ascontiguousarray(list(bits), np.uint8)
        self._lib.t99_call_message(self._call, _ptr(bits), len(bits), now)

    def apply(self, frame, now=0.0):
        """sacch + facch of a frame from parse() in one call."""
        self._lib.t99_call_frame(self._call, ctypes.addressof(frame._raw), now)

    source = property(lambda self: self._info().source.decode("utf-8"))
    destination = property(lambda self: self._info().destination.decode("utf-8"))
    name = property(lambda self: self._info().name.decode("utf-8", "replace"))
    kind = property(lambda self: None if self._info().kind < 0 else self._info().kind)
    group = property(lambda self: None if self._info().group < 0 else self._info().group)
    emergency = property(lambda self: self._info().emergency)
    codec = property(lambda self: None if self._info().codec < 0 else self._info().codec)
    last_message = property(lambda self: None if self._info().last_message < 0 else self._info().last_message)
    ended = property(lambda self: bool(self._info().ended),
                     lambda self, value: self._lib.t99_call_set_ended(self._call, int(bool(value))))
    summary = reference.CallInfo.summary


def frames_to_info48(frames):
    """Hard-decision TCH frames [N, 72] (0/1) -> (info48 [N, 48] uint8, Golay distances [N, 2])."""
    frames = np.ascontiguousarray(frames, np.uint8).reshape(-1, 72)
    info = np.zeros((len(frames), 48), np.uint8)
    distance = np.zeros((len(frames), 2), np.intc)
    library().t99_tch_info48(_ptr(frames), len(frames), _ptr(info), _ptr(distance))
    return info, distance.astype(np.int64)


def soft_info48(llr):
    """LLRs [N, 72] (positive = 1) -> (info48, distances)."""
    llr = np.ascontiguousarray(llr, np.float32).reshape(-1, 72)
    info = np.zeros((len(llr), 48), np.uint8)
    distance = np.zeros((len(llr), 2), np.intc)
    library().t99_tch_info48_soft(_ptr(llr), len(llr), _ptr(info), _ptr(distance))
    return info, distance.astype(np.int64)
