# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""ctypes wrapper of the C port (c/ambe2.c), same interface as ambe2.decoder.Decoder.

    from ambe2.fast import Decoder, available
    d = Decoder(); r = d.decode(frame9, "DIBIT36")   # r.pcm int16[160], r.pcm_float, r.meta

Build the library with ``python tools/build_c.py``. The C port matches the Python
reference exactly in all integer state and decisions; floats agree to rounding
(tests/test_c_port.py).
"""
import ctypes
import math
import os
from pathlib import Path

import numpy as np

from .bitio import InputInvalid
from .decoder import PROFILE_ID, SOFT_PROFILE_ID, DecoderState, FrameResult, NumericInvalid

_LIB_PATH = Path(__file__).with_name("_ambe2c.dll" if os.name == "nt" else "_ambe2c.so")
FORMAT_CODES = {"DIBIT36": 0, "CODE72": 1, "INFO49": 2, "T49": 3}
_ACTIONS = ("VOICE", "SILENCE", "REPEAT", "MUTED", "TONE", "ZERO_TONE")
_WIRES = ("VOICE", "SILENCE", "TONE", "ZERO_TONE", "ERASURE", "INVALID_TONE_MARKER",
          "INVALID_TONE_ID", "INVALID_TONE_SYNTAX", "UNTRUSTED_FEC", "MISSING")
_ORIGINS = ("HARD_REPORT", "DECLARED_CLEAN", "NOT_OBSERVED", "SOFT_REPORT")
_MUTE = (None, "R", "INVALID_RUN")


class Meta(ctypes.Structure):
    _fields_ = [("action", ctypes.c_int), ("wire", ctypes.c_int), ("origin", ctypes.c_int),
                ("mute_reason", ctypes.c_int), ("e0", ctypes.c_int), ("e1", ctypes.c_int),
                ("T", ctypes.c_int), ("R", ctypes.c_double), ("invalid_run", ctypes.c_int),
                ("frame_index", ctypes.c_uint64), ("u", ctypes.c_uint32 * 4),
                ("has_b", ctypes.c_int), ("b", ctypes.c_int * 9),
                ("has_tone", ctypes.c_int), ("tone_ad", ctypes.c_int), ("tone_ids", ctypes.c_int * 4),
                ("tone_copy_mismatch", ctypes.c_int), ("has_model", ctypes.c_int),
                ("f", ctypes.c_double), ("gamma", ctypes.c_double), ("SE", ctypes.c_double),
                ("VM", ctypes.c_double), ("AM", ctypes.c_double), ("aM", ctypes.c_double),
                ("L", ctypes.c_int), ("tau", ctypes.c_uint64),
                ("v", ctypes.c_uint8 * 56), ("vbar", ctypes.c_uint8 * 56),
                ("has_synth", ctypes.c_int), ("luv", ctypes.c_int), ("uw_imag_max", ctypes.c_double),
                ("soft", ctypes.c_int), ("soft_d0", ctypes.c_int), ("soft_d1", ctypes.c_int)]


_H = ctypes.c_double * 57


class State(ctypes.Structure):
    """Mirror of ambe2_state (c/ambe2.h)."""
    _fields_ = [("last_gamma", ctypes.c_double), ("last_L", ctypes.c_int), ("last_lambda", _H),
                ("prev_f", ctypes.c_double), ("prev_L", ctypes.c_int), ("prev_K", ctypes.c_int),
                ("prev_v", _H), ("prev_vbar", _H), ("prev_M", _H), ("prev_E", _H),
                ("phi", _H), ("psi", _H), ("uw_prev", ctypes.c_double * 256),
                ("noise_seed", ctypes.c_uint32), ("SE", ctypes.c_double), ("tau", ctypes.c_uint64),
                ("R", ctypes.c_double), ("invalid_run", ctypes.c_int), ("comfort_q", ctypes.c_uint64),
                ("tone_p1", ctypes.c_uint32), ("tone_p2", ctypes.c_uint32),
                ("frame_index", ctypes.c_uint64), ("sample_position", ctypes.c_uint64)]


_ARRAYS = ("last_lambda", "prev_v", "prev_vbar", "prev_M", "prev_E", "phi", "psi", "uw_prev")
_lib = None


def _load():
    global _lib
    if _lib is None and _LIB_PATH.exists():
        lib = ctypes.CDLL(str(_LIB_PATH))
        lib.ambe2_create.restype = ctypes.c_void_p
        lib.ambe2_destroy.argtypes = [ctypes.c_void_p]
        lib.ambe2_reset.argtypes = [ctypes.c_void_p]
        pcm = ctypes.POINTER(ctypes.c_int16)
        dbl = ctypes.POINTER(ctypes.c_double)
        lib.ambe2_decode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     pcm, dbl, ctypes.POINTER(Meta)]
        lib.ambe2_decode_missing.argtypes = [ctypes.c_void_p, pcm, dbl, ctypes.POINTER(Meta)]
        lib.ambe2_decode_soft.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int,
                                          ctypes.c_int, pcm, dbl, ctypes.POINTER(Meta)]
        lib.ambe2_spec_sha256.restype = ctypes.c_char_p
        lib.ambe2_get_state.argtypes = [ctypes.c_void_p, ctypes.POINTER(State)]
        lib.ambe2_set_state.argtypes = [ctypes.c_void_p, ctypes.POINTER(State)]
        if lib.ambe2_state_size() != ctypes.sizeof(State):
            raise ImportError("ambe2_state layout mismatch between c/ambe2.h and fast.py")
        _lib = lib
    return _lib


def available():
    return _load() is not None


def spec_sha256():
    return _load().ambe2_spec_sha256().decode()


def _meta_dict(m):
    meta = {"profile": PROFILE_ID, "frame_index": m.frame_index, "quality": _ORIGINS[m.origin],
            "e0": None if m.e0 < 0 else m.e0, "e1": None if m.e1 < 0 else m.e1,
            "T": None if m.T < 0 else m.T}
    if m.origin != 2:
        meta["u"] = tuple(m.u)
    if m.soft:
        meta.update(profile=SOFT_PROFILE_ID, soft_d0=m.soft_d0, soft_d1=m.soft_d1)
    if m.has_tone:
        ids = tuple(m.tone_ids)
        meta.update(tone_AD=m.tone_ad, tone_ids=ids, tone_copy_mismatch=bool(m.tone_copy_mismatch))
    if m.has_b:
        meta["b"] = tuple(m.b)
    if m.mute_reason:
        meta["mute_reason"] = _MUTE[m.mute_reason]
    if m.has_synth:
        meta.update(Luv=m.luv, uw_imag_max=m.uw_imag_max)
    if m.has_model:
        meta.update(f=m.f, L=m.L, gamma=m.gamma, SE=m.SE, tau=m.tau,
                    VM="inf" if math.isinf(m.VM) else m.VM, AM=m.AM, aM=m.aM,
                    v=tuple(m.v[:m.L]), vbar=tuple(m.vbar[:m.L]))
    meta.update(wire_type=_WIRES[m.wire], action=_ACTIONS[m.action], R=m.R, invalid_run=m.invalid_run)
    return meta


class Decoder:
    """C-backed decoder with the interface of ambe2.decoder.Decoder."""

    def __init__(self):
        lib = _load()
        if lib is None:
            raise ImportError(f"C port not built: {_LIB_PATH} (run tools/build_c.py)")
        self._lib = lib
        self._h = lib.ambe2_create()
        if not self._h:
            raise MemoryError("ambe2_create failed")

    def __del__(self):
        h, self._h = getattr(self, "_h", None), None
        if h:
            self._lib.ambe2_destroy(h)

    def reset(self):
        self._lib.ambe2_reset(self._h)

    @property
    def state(self):
        """Snapshot of the C state as a DecoderState (changing it has no effect
        until it is assigned back with ``decoder.state = st``)."""
        raw = State()
        self._lib.ambe2_get_state(self._h, ctypes.byref(raw))
        st = DecoderState()
        for name, _ in State._fields_:
            value = getattr(raw, name)
            setattr(st, name, np.array(value[:], dtype=float) if name in _ARRAYS else value)
        return st

    @state.setter
    def state(self, st):
        raw = State()
        for name, ctype in State._fields_:
            value = getattr(st, name)
            if name in _ARRAYS:
                getattr(raw, name)[:] = [float(x) for x in value]
            else:
                setattr(raw, name, value)
        self._lib.ambe2_set_state(self._h, ctypes.byref(raw))

    def decode(self, data=None, fmt="DIBIT36", quality=None, declared_clean=False, missing=False,
               soft_codeword=None):
        pcm = (ctypes.c_int16 * 160)()
        flt = (ctypes.c_double * 160)()
        meta = Meta()
        if missing:
            if data is not None or soft_codeword is not None:
                raise InputInvalid("MISSING_20MS carries no bits")
            rc = self._lib.ambe2_decode_missing(self._h, pcm, flt, ctypes.byref(meta))
        elif soft_codeword is not None:
            if fmt not in ("DIBIT36", "CODE72") or quality is not None or declared_clean:
                raise InputInvalid("a soft codeword needs 72-bit input without other quality")
            if not isinstance(data, (bytes, bytearray)) or not isinstance(soft_codeword, (bytes, bytearray))                     or len(data) != len(soft_codeword):
                raise InputInvalid("hard and soft frames must be bytes of equal length")
            rc = self._lib.ambe2_decode_soft(self._h, bytes(data), bytes(soft_codeword), len(data),
                                             FORMAT_CODES[fmt], pcm, flt, ctypes.byref(meta))
        else:
            if fmt not in FORMAT_CODES:
                raise InputInvalid(f"unknown format {fmt!r}")
            if not isinstance(data, (bytes, bytearray)):
                raise InputInvalid("frame data must be bytes")
            e0 = e1 = failure = 0
            if declared_clean and quality is not None:
                raise InputInvalid("quality and declared_clean are exclusive")
            if declared_clean:
                mode = 2
            elif quality is not None:
                mode = 1
                e0, e1 = quality[0], quality[1]
                if not (isinstance(e0, int) and isinstance(e1, int)):
                    raise InputInvalid("quality must be integers")
                failure = int(bool(quality[2] if len(quality) > 2 else e0 == 4))
            else:
                mode = 0
            rc = self._lib.ambe2_decode(self._h, bytes(data), len(data), FORMAT_CODES[fmt], mode,
                                        e0, e1, failure, pcm, flt, ctypes.byref(meta))
        if rc == -1:
            raise InputInvalid("INPUT_INVALID (C port)")
        if rc == -2:
            raise NumericInvalid("NUMERIC_INVALID (C port)")
        return FrameResult(np.frombuffer(bytes(pcm), dtype="<i2").copy(),
                           np.frombuffer(bytes(flt), dtype=float).copy(), _meta_dict(meta))
