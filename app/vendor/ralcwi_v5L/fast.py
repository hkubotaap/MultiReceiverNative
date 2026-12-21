# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""ctypes wrapper of the C port (c/ralcwi.c) with the interfaces of the Python reference.

    from ralcwi.fast import Encoder, CallSynth, available
    payload = Encoder().encode(pcm640)            # 36 bytes
    call = CallSynth(); pcm = call.feed(payload)   # int16, multiples of 640 samples

Build the library with ``python tools/build_c.py``. The C port takes the same integer decisions as the
reference and agrees with its floats to rounding (tests/test_c_port.py).
"""
import ctypes
import os
from pathlib import Path

import numpy as np

from .model import PACKET, PAYLOAD_BYTES, model

_LIB_PATH = Path(__file__).with_name("_ralcwi_v5Lc.dll" if os.name == "nt" else "_ralcwi_v5Lc.so")
ABI_VERSION = 3
_lib = None
_load_error = None
_cmodel = None


class ModelData(ctypes.Structure):
    _fields_ = [("table", ctypes.c_void_p), ("bands_hz", ctypes.c_void_p), ("base_abs_db", ctypes.c_void_p),
                ("floor_shape_db", ctypes.c_void_p),
                ("pitch_positions", ctypes.c_void_p), ("pitch_weights", ctypes.c_void_p),
                ("level_positions", ctypes.c_void_p), ("level_weights", ctypes.c_void_p),
                ("fine1", ctypes.c_void_p), ("fine2", ctypes.c_void_p), ("voicing", ctypes.c_void_p),
                ("group_A", ctypes.c_void_p), ("group_R", ctypes.c_void_p), ("group_Q", ctypes.c_void_p),
                ("base_A", ctypes.c_void_p), ("base_R", ctypes.c_void_p), ("base_Q", ctypes.c_void_p),
                ("check_matrix", ctypes.c_void_p), ("check_parity", ctypes.c_void_p),
                ("pivots", ctypes.c_void_p), ("base_payload", ctypes.c_void_p), ("quiet_payload", ctypes.c_void_p),
                ("nA", ctypes.c_int), ("nR", ctypes.c_int), ("nQ", ctypes.c_int), ("nb", ctypes.c_int),
                ("bits_A", ctypes.c_int), ("bits_R", ctypes.c_int), ("bits_Q", ctypes.c_int),
                ("n_checks", ctypes.c_int), ("n_pivots", ctypes.c_int), ("partial_mix", ctypes.c_double)]


class Params(ctypes.Structure):
    _fields_ = [("valid", ctypes.c_int), ("idx", ctypes.c_int*4), ("level", ctypes.c_int*4),
                ("voiced", ctypes.c_int*4), ("A", ctypes.c_int*4), ("R", ctypes.c_int*4), ("Q", ctypes.c_int*4)]


def _load():
    global _lib, _load_error
    if _lib is None and _load_error is None:
        try:
            lib = ctypes.CDLL(str(_LIB_PATH))
            if lib.ralcwi_abi_version() != ABI_VERSION:
                raise OSError(f"ABI {lib.ralcwi_abi_version()} != {ABI_VERSION}")
            p = ctypes.c_void_p
            lib.ralcwi_model_create.restype = p
            lib.ralcwi_model_create.argtypes = [ctypes.POINTER(ModelData)]
            lib.ralcwi_unpack.argtypes = [p, ctypes.c_char_p, ctypes.POINTER(Params)]
            lib.ralcwi_pack.argtypes = [p, ctypes.POINTER(Params), ctypes.c_char_p]
            lib.ralcwi_encoder_create.restype = p
            lib.ralcwi_encoder_create.argtypes = [p]
            lib.ralcwi_encoder_reset.argtypes = [p]
            lib.ralcwi_encoder_free.argtypes = [p]
            lib.ralcwi_encode.argtypes = [p, ctypes.POINTER(ctypes.c_double), ctypes.c_char_p, ctypes.POINTER(Params)]
            lib.ralcwi_synth_create.restype = p
            lib.ralcwi_synth_create.argtypes = [p, ctypes.c_uint64, ctypes.c_double]
            lib.ralcwi_synth_feed.argtypes = [p, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int16), ctypes.c_int]
            lib.ralcwi_synth_finish.argtypes = [p, ctypes.POINTER(ctypes.c_int16), ctypes.c_int]
            lib.ralcwi_synth_pending.argtypes = [p]
            lib.ralcwi_synth_stats.argtypes = [p, ctypes.POINTER(ctypes.c_int64)]
            lib.ralcwi_synth_free.argtypes = [p]
            _lib = lib
        except (OSError, AttributeError) as exc:
            _load_error = f"{type(exc).__name__}: {exc}"
    return _lib


def available():
    return _load() is not None


def load_error():
    _load()
    return _load_error


def _ptr(a):
    return a.ctypes.data_as(ctypes.c_void_p)


class _CModel:
    """The reference model's arrays handed to the C library once (the library copies them)."""

    def __init__(self, m):
        lib = _load()
        if lib is None:
            raise OSError(f"RALCWI C library unavailable: {_load_error}")
        c = np.ascontiguousarray
        z = np.load(m.path)
        keep = {"table": c(z["table"], np.float32), "bands_hz": c(m.edges, np.float64),
                "base_abs_db": c(m.base_abs_db, np.float64), "floor_shape_db": c(m.floor_shape, np.float64),
                "pitch_positions": c(m.pitch_positions, np.int16), "pitch_weights": c(m.pitch_weights, np.int16),
                "level_positions": c(m.level_positions, np.int16), "level_weights": c(m.level_weights, np.int16),
                "fine1": c(m.fine1, np.int16), "fine2": c(m.fine2, np.int16), "voicing": c(m.voicing, np.int16),
                "check_matrix": c(m.matrix, np.uint8), "check_parity": c(m.parity, np.uint8),
                "pivots": c(m.pivots, np.int16), "base_payload": c(np.packbits(m.base_payload), np.uint8),
                "quiet_payload": np.frombuffer(m.quiet_payload, np.uint8).copy()}
        for name in "ARQ":
            group, base = m.groups[name]
            keep[f"group_{name}"], keep[f"base_{name}"] = c(group, np.int16), c(base, np.uint8)
        self.keep = keep                                           # the C side copies; keep until created
        data = ModelData(**{k: _ptr(v) for k, v in keep.items()}, nA=m.shape[0], nR=m.shape[1], nQ=m.shape[2], nb=m.nb,
                         bits_A=len(m.groups["A"][1]), bits_R=len(m.groups["R"][1]), bits_Q=len(m.groups["Q"][1]),
                         n_checks=m.matrix.shape[0], n_pivots=len(m.pivots), partial_mix=float(m.partial_mix))
        self.handle = lib.ralcwi_model_create(ctypes.byref(data))
        if not self.handle:
            raise OSError("ralcwi_model_create failed")
        self.m = m


def cmodel():
    global _cmodel
    if _cmodel is None:
        _cmodel = _CModel(model())
    return _cmodel


def unpack(payload):
    p = Params()
    _load().ralcwi_unpack(cmodel().handle, bytes(payload), ctypes.byref(p))
    return _params_dict(p)


def _params_dict(p):
    return {"valid": bool(p.valid), "idx": list(p.idx), "level": list(p.level), "voiced": [bool(v) for v in p.voiced],
            "A": list(p.A), "R": list(p.R), "Q": list(p.Q)}


class Encoder:
    """Same interface as ralcwi.encoder.Encoder: encode(640 samples at 8 kHz, int16 scale) -> 36 bytes."""

    def __init__(self):
        self.lib, self.model = _load(), cmodel()
        self.handle = self.lib.ralcwi_encoder_create(self.model.handle)
        if not self.handle:
            raise MemoryError("ralcwi_encoder_create failed")
        self.last = None

    def reset(self):
        self.lib.ralcwi_encoder_reset(self.handle)
        self.last = None

    def encode(self, pcm):
        x = np.ascontiguousarray(np.asarray(pcm, np.float64).reshape(-1))
        if len(x) != PACKET:
            raise ValueError("RALCWI encoder needs 640 finite samples at 8 kHz")
        out = ctypes.create_string_buffer(PAYLOAD_BYTES)
        p = Params()
        rc = self.lib.ralcwi_encode(self.handle, x.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), out, ctypes.byref(p))
        if rc == -1:
            raise ValueError("RALCWI encoder needs 640 finite samples at 8 kHz")
        if rc:
            raise ValueError(f"RALCWI encoder error {rc}")
        d = _params_dict(p)
        self.last = (d["idx"], d["level"], d["voiced"], list(zip(d["A"], d["R"], d["Q"])))
        return out.raw

    def analyse(self, pcm):
        self.encode(pcm)
        return self.last

    def __del__(self):
        if getattr(self, "handle", None):
            self.lib.ralcwi_encoder_free(self.handle)
            self.handle = None


class CallSynth:
    """Same interface as ralcwi.synth.CallSynth (feed / finish / stats / pending)."""

    def __init__(self, seed=0, background_db=0.0):
        self.lib, self.model = _load(), cmodel()
        self.handle = self.lib.ralcwi_synth_create(self.model.handle, int(seed) & 0xFFFFFFFFFFFFFFFF, float(background_db))
        if not self.handle:
            raise MemoryError("ralcwi_synth_create failed")

    def _run(self, call, extra):
        cap = (self.lib.ralcwi_synth_pending(self.handle)+extra)*PACKET
        out = np.zeros(max(cap, 1), np.int16)
        n = call(out.ctypes.data_as(ctypes.POINTER(ctypes.c_int16)), cap)
        if n < 0:
            raise ValueError(f"RALCWI synthesis error {n}")
        return out[:n].copy()

    def feed(self, payload, missed=0):
        missed = max(0, int(missed))
        data = None if payload is None else bytes(payload)
        if data is not None and len(data) != PAYLOAD_BYTES:
            raise ValueError("RALCWI payload must be 36 bytes")
        return self._run(lambda buf, cap: self.lib.ralcwi_synth_feed(self.handle, data, missed, buf, cap), missed+1)

    def finish(self):
        return self._run(lambda buf, cap: self.lib.ralcwi_synth_finish(self.handle, buf, cap), 0)

    @property
    def pending(self):
        return self.lib.ralcwi_synth_pending(self.handle)

    @property
    def stats(self):
        s = (ctypes.c_int64*5)()
        self.lib.ralcwi_synth_stats(self.handle, s)
        return dict(zip(("packets", "valid", "concealed", "lost", "voiced_subframes"), map(int, s)))

    def __del__(self):
        if getattr(self, "handle", None):
            self.lib.ralcwi_synth_free(self.handle)
            self.handle = None
