# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C batching for ordinary library playback, borrowing the selected codec state.

No codec selection, synthesis implementation or CRC policy lives here. Detailed
diagnostics and Python decoder overrides retain the existing per-event adapter.
"""
import ctypes as ct
from functools import lru_cache
import hashlib
import importlib
import json
import os
from pathlib import Path

import numpy as np
from core.audio.recording_io import PackedFrames


class Functions(ct.Structure):
    _fields_ = [(name, ct.c_void_p) for name in ("decode", "missing", "fec", "pn", "xor_burst")]


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest_path = folder / "library_decode.json"
    if os.name != "nt" or not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    name = manifest["library"]
    if manifest.get("abi") != 1 or Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid library decoder manifest")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Library decoder hash mismatch")
    dll = ct.CDLL(str(path))
    dll.library_decode_abi.restype = ct.c_uint32
    if dll.library_decode_abi() != 1:
        raise ValueError("Unsupported library decoder ABI")
    dll.library_decode_run.argtypes = [ct.POINTER(Functions), ct.c_void_p, ct.c_void_p,
        ct.c_uint32, ct.c_uint32, ct.c_void_p, ct.c_uint64, ct.c_void_p, ct.POINTER(ct.c_uint32)]
    dll.library_decode_run.restype = ct.c_int
    if hasattr(dll, "library_decode_soft_frame"):
        dll.library_decode_soft_frame.argtypes = [ct.POINTER(Functions), ct.c_void_p, ct.c_void_p,
            ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32)]
        dll.library_decode_soft_frame.restype = ct.c_int
    if hasattr(dll, "library_decode_soft_info"):
        dll.library_decode_soft_info.argtypes = [ct.POINTER(Functions), ct.c_void_p,
            ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p,
            ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32)]
        dll.library_decode_soft_info.restype = ct.c_int
    if hasattr(dll, "library_decode_frame"):
        dll.library_decode_frame.argtypes = [ct.POINTER(Functions), ct.c_void_p, ct.c_void_p,
            ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_uint32)]
        dll.library_decode_frame.restype = ct.c_int
    if hasattr(dll, "library_decode_missing"):
        dll.library_decode_missing.argtypes = [ct.POINTER(Functions), ct.c_void_p, ct.c_uint32,
            ct.c_void_p, ct.c_uint64, ct.c_void_p]
        dll.library_decode_missing.restype = ct.c_int
    return dll


def decode_frame(engine, raw=None, info=None, kind=0, soft=None):
    from core.audio.independent_ambe import IndependentAmbe
    if (type(engine) is not IndependentAmbe
            or getattr(engine._run, "__func__", None) is not IndependentAmbe._run
            or getattr(engine._quality, "__func__", None) is not IndependentAmbe._quality):
        return None
    dll = library()
    if dll is None or not hasattr(dll, "library_decode_frame"):
        return None
    if soft is not None:
        symbol = "library_decode_soft_frame" if kind == 0 else "library_decode_soft_info"
        if kind not in (0, 1) or not hasattr(dll, symbol):
            return None
        if kind == 0 and getattr(engine._run_strict, "__func__", None) is not IndependentAmbe._run_strict:
            return None
    decoder = engine.decoder
    binding = getattr(engine, "_native_frame_binding", None)
    if binding is None or binding[0] is not decoder:
        try:
            fast = importlib.import_module(engine._mod.__name__ + ".fast")
        except (ImportError, OSError):
            return None
        if type(decoder) not in tuple(getattr(fast, name, None) for name in ("Decoder", "PhaseDecoder")):
            return None
        codec = decoder._lib
        pointer = lambda f: ct.cast(f, ct.c_void_p).value
        functions = Functions(pointer(codec.ambe2_decode), pointer(codec.ambe2_decode_missing),
                              pointer(codec.ambe2_fec), None, None)
        binding = engine._native_frame_binding = (decoder, fast, functions, pointer(codec.ambe2_decode_soft))
    _, fast, functions, soft_function = binding
    if getattr(engine._decode, "__func__", None) is not getattr(fast.Decoder, "decode_playback", None):
        return None
    raw = bytes(raw) if raw is not None else None
    info = bytes(info) if info is not None else None
    if kind not in (0, 1, 2) or (kind < 2 and (raw is None or len(raw) != 9)) or (kind and (info is None or len(info) < 7)):
        return None
    soft = bytes(soft) if soft is not None else None
    if soft is not None and len(soft) != 9:
        return None
    pcm, meta, errors = np.empty(160, np.int16), fast.Meta(), ct.c_uint32()
    if soft is not None:
        rejects = ct.c_uint32()
        if kind == 0:
            result = dll.library_decode_soft_frame(ct.byref(functions), soft_function, decoder._h,
                ct.c_char_p(raw), ct.c_char_p(soft), pcm.ctypes.data, ct.byref(meta), ct.byref(errors), ct.byref(rejects))
        else:
            result = dll.library_decode_soft_info(ct.byref(functions), decoder._h,
                ct.c_char_p(raw), ct.c_char_p(soft), ct.c_char_p(info), pcm.ctypes.data,
                ct.byref(meta), ct.byref(errors), ct.byref(rejects))
        engine.soft_rejects += rejects.value
        if result == -3:
            raise engine._mod.NumericInvalid("NUMERIC_INVALID (C port)")
    else:
        result = dll.library_decode_frame(ct.byref(functions), decoder._h,
            ct.c_char_p(raw) if raw is not None else None, ct.c_char_p(info) if info is not None else None,
            kind, pcm.ctypes.data, ct.byref(meta), ct.byref(errors))
    if result:
        raise RuntimeError("Native frame decode failed (state must not be retried): " + str(result))
    engine.input_errors += errors.value
    engine._last_result = fast.PlaybackResult(pcm, meta, decoder._phase, decoder._shelf)
    return pcm, engine._last_result.action


def missing_frames(engine, frames):
    frames = max(0, int(frames))
    if not frames:
        return np.zeros(0, np.int16)
    try:
        fast = importlib.import_module(engine._mod.__name__ + ".fast")
    except (ImportError, OSError):
        return None
    decoder = engine.decoder
    if (type(decoder) not in tuple(getattr(fast, name, None) for name in ("Decoder", "PhaseDecoder"))
            or getattr(engine._decode, "__func__", None) is not getattr(fast.Decoder, "decode_playback", None)):
        return None
    dll = library()
    if dll is None or not hasattr(dll, "library_decode_missing"):
        return None
    if frames > 0xffffffff:
        raise ValueError("Missing-frame batch is too large")
    pcm, meta = np.empty(frames*160, np.int16), fast.Meta()
    functions = Functions(None, ct.cast(decoder._lib.ambe2_decode_missing, ct.c_void_p).value, None, None, None)
    result = dll.library_decode_missing(ct.byref(functions), decoder._h, frames, pcm.ctypes.data, len(pcm), ct.byref(meta))
    if result:
        raise RuntimeError("Native missing-frame decode failed (state must not be retried): " + str(result))
    engine._last_result = fast.PlaybackResult(pcm[-160:].copy(), meta, decoder._phase, decoder._shelf)
    return pcm


def decode_frames(engine, frames, key):
    """Return owned PCM, or None when the original adapter must handle this input.

    Caller serializes access to its codec. Failures after entering C propagate;
    retrying against already-advanced codec state would corrupt the time line.
    """
    if not isinstance(frames, (list, tuple, PackedFrames)) or not isinstance(key, int):
        return None
    try:
        fast = importlib.import_module(engine._mod.__name__ + ".fast")
    except (ImportError, OSError):
        return None
    decoder = engine.decoder
    if type(decoder) not in tuple(getattr(fast, name, None) for name in ("Decoder", "PhaseDecoder")):
        return None
    if getattr(engine._decode, "__func__", None) is not getattr(fast.Decoder, "decode_playback", None):
        return None
    dll = library()
    if dll is None:
        return None
    key = max(0, key)
    if key:
        from core.crypto.secret_key import split_secret_key
        split_secret_key(key)
    if isinstance(frames, PackedFrames):
        if key and frames.blocks_per_frame != 4:
            return None
        owner, source, blocks = frames.native_buffer()
    else:
        if any((key and len(burst) != 4) or any(not isinstance(block, (bytes, bytearray)) or len(block) != 9
                                             for block in burst) for burst in frames):
            return None
        payload = b"".join(bytes(block) for burst in frames for block in burst)
        owner = source = ct.c_char_p(payload)
        blocks = len(payload) // 9
    if not blocks:
        return np.zeros(0, np.int16)
    if blocks > 0xffffffff:
        raise ValueError("Library decode batch is too large")
    pcm = np.empty(blocks * 160, np.int16)
    meta, errors = fast.Meta(), ct.c_uint32()
    pointer = lambda function: ct.cast(function, ct.c_void_p).value
    codec = decoder._lib
    functions = Functions(pointer(codec.ambe2_decode), pointer(codec.ambe2_decode_missing),
                          pointer(codec.ambe2_fec), None, None)
    if key:
        from core.crypto.native_secret import library as privacy_library
        privacy = privacy_library()
        functions.pn, functions.xor_burst = pointer(privacy.t98_secret_pn), pointer(privacy.t98_secret_xor)
    result = dll.library_decode_run(ct.byref(functions), decoder._h, source, blocks, key,
                                   pcm.ctypes.data, len(pcm), ct.byref(meta), ct.byref(errors))
    if result:
        raise RuntimeError("Native library decode failed (state must not be retried): " + str(result))
    engine.input_errors += errors.value
    engine._last_result = fast.PlaybackResult(pcm[-160:].copy(), meta, decoder._phase, decoder._shelf)
    return pcm
