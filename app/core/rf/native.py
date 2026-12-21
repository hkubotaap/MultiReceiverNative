# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ctypes binding of core/rf/chanbank (chanbank.dll): C channel bank + DQPSK timing search.

No GNU Radio import here, so offline analysis can use the library too.
"""
import ctypes
import os
import sys
from pathlib import Path

DLL_DIR = Path(__file__).resolve().parent / "chanbank"
DLL_NAME = "chanbank.dll" if sys.platform == "win32" else "libchanbank.so"

_lib = None


def load_library():
    """The compiled library, or raise OSError (missing build, FFTW not on PATH)."""
    global _lib
    if _lib is not None:
        return _lib
    path = DLL_DIR / DLL_NAME
    if not path.exists():
        raise OSError(f"{path} is missing; build it with {DLL_DIR / 'build_chanbank.bat'}")
    if sys.platform == "win32":
        # fftw3f.dll lives in the conda env's Library\bin.
        for base in {Path(sys.prefix), Path(sys.executable).resolve().parent}:
            library_bin = base / "Library" / "bin"
            if library_bin.is_dir():
                os.add_dll_directory(str(library_bin))
    lib = ctypes.CDLL(str(path))
    c_float_p = ctypes.POINTER(ctypes.c_float)
    lib.cb_create.restype = ctypes.c_void_p
    lib.cb_create.argtypes = [
        ctypes.c_int, ctypes.c_int, c_float_p, ctypes.c_int,
        ctypes.c_double, ctypes.c_double, ctypes.c_float, ctypes.c_int,
        c_float_p, ctypes.c_int,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_int,
    ]
    lib.cb_destroy.argtypes = [ctypes.c_void_p]
    lib.cb_set_threshold.argtypes = [ctypes.c_void_p, ctypes.c_double]
    lib.cb_set_enabled.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.cb_threads.argtypes = [ctypes.c_void_p]
    lib.cb_threads.restype = ctypes.c_int
    lib.cb_process.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                               ctypes.c_int, ctypes.c_void_p]
    lib.cb_process.restype = ctypes.c_int
    lib.cb_powers.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_double)]
    lib.cb_powers.restype = None
    lib.cb_set_lookback.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.cb_set_lookback.restype = ctypes.c_int
    lib.cb_lookback.argtypes = [ctypes.c_void_p, ctypes.c_int, c_float_p, ctypes.c_int]
    lib.cb_lookback.restype = ctypes.c_int
    lib.cb_pending.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.cb_pending.restype = ctypes.c_int
    lib.cb_backlogs.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    lib.cb_backlogs.restype = None
    lib.cb_set_iq_lookback.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.cb_set_iq_lookback.restype = ctypes.c_int
    lib.cb_iq_lookback.argtypes = [ctypes.c_void_p, ctypes.c_int, c_float_p, ctypes.c_int]
    lib.cb_iq_lookback.restype = ctypes.c_int
    c_double_p = ctypes.POINTER(ctypes.c_double)
    lib.dq_phase_search.argtypes = [c_double_p, c_double_p, ctypes.c_int, ctypes.c_double, ctypes.c_double,
                                    ctypes.c_double, ctypes.c_int, c_double_p, ctypes.c_int,
                                    c_double_p, c_double_p, c_double_p, c_double_p]
    lib.dq_phase_search.restype = ctypes.c_int
    lib.dq_sosfilt.argtypes = [c_double_p, ctypes.c_int, c_double_p, ctypes.c_int, c_double_p]
    lib.dq_sosfilt.restype = None
    if hasattr(lib, "fr_refine"):   # a chanbank.dll built before frame_refine.c lacks it
        lib.fr_refine.argtypes = [c_float_p, ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double,
                                  ctypes.c_int, c_float_p]
        lib.fr_refine.restype = ctypes.c_int
    if hasattr(lib, "sl_candidates"):   # likewise for sync_lookback.c
        c_int_p = ctypes.POINTER(ctypes.c_int)
        lib.sl_candidates.argtypes = [c_double_p, ctypes.c_int, ctypes.c_int, ctypes.c_double, ctypes.c_int,
                                      c_double_p, ctypes.c_int, c_int_p,
                                      ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_int,
                                      c_int_p, c_int_p, c_double_p, c_double_p, c_double_p]
        lib.sl_candidates.restype = ctypes.c_int
    if hasattr(lib, "vt_decode"):       # and for viterbi.c (core/protocol/viterbi.py)
        lib.vt_set_trellis.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                       ctypes.POINTER(ctypes.c_byte)]
        lib.vt_set_trellis.restype = None
        lib.vt_decode.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.POINTER(ctypes.c_ubyte),
                                  ctypes.POINTER(ctypes.c_byte)]
        lib.vt_decode.restype = ctypes.c_int
    if hasattr(lib, "fe_create"):       # and for frontend.c (core/rf/frontend.py)
        c_int, c_double = ctypes.c_int, ctypes.c_double
        c_int_p = ctypes.POINTER(ctypes.c_int)
        lib.fe_create.argtypes = [c_int, c_float_p, c_int, c_int, c_int, c_float_p, c_int, c_int, c_double, c_int,
                                  c_int_p, c_int]
        lib.fe_create.restype = ctypes.c_void_p
        lib.fe_destroy.argtypes = [ctypes.c_void_p]
        lib.fe_destroy.restype = None
        lib.fe_set_phase_inc.argtypes = [ctypes.c_void_p, c_double]
        lib.fe_set_phase_inc.restype = None
        lib.fe_set_correct.argtypes = [ctypes.c_void_p, c_int]
        lib.fe_set_correct.restype = None
        lib.fe_set_map.argtypes = [ctypes.c_void_p, c_int_p, c_int]
        lib.fe_set_map.restype = None
        lib.fe_max_input.argtypes = [ctypes.c_void_p, c_int]
        lib.fe_max_input.restype = c_int
        lib.fe_max_steps.argtypes = [ctypes.c_void_p, c_int]
        lib.fe_max_steps.restype = c_int
        lib.fe_process.argtypes = [ctypes.c_void_p, c_float_p, c_int, c_float_p, c_float_p, c_int, c_float_p, c_int, c_int_p]
        lib.fe_process.restype = c_int
    if hasattr(lib, "sd_xl_create"):    # and for streamdsp.c (core/rf/native_dsp.py)
        vp, c_int, c_double = ctypes.c_void_p, ctypes.c_int, ctypes.c_double
        lib.sd_xl_create.argtypes = [c_int, c_float_p, c_int, c_double, c_double]
        lib.sd_xl_create.restype = vp
        lib.sd_xl_set_center.argtypes = [vp, c_double]
        lib.sd_xl_set_center.restype = None
        lib.sd_xl_process.argtypes = [vp, c_float_p, c_int, c_float_p, c_int]
        lib.sd_xl_process.restype = c_int
        lib.sd_xl_destroy.argtypes = [vp]
        lib.sd_xl_destroy.restype = None
        lib.sd_rs_create.argtypes = [c_int, c_int, c_float_p, c_int]
        lib.sd_rs_create.restype = vp
        lib.sd_rs_process.argtypes = [vp, c_float_p, c_int, c_float_p, c_int]
        lib.sd_rs_process.restype = c_int
        lib.sd_rs_destroy.argtypes = [vp]
        lib.sd_rs_destroy.restype = None
    if hasattr(lib, "ss_scan_rows"):    # and for sync_scan.c (core/rf/sync_word_correlator.py)
        vp, c_int, c_float = ctypes.c_void_p, ctypes.c_int, ctypes.c_float
        lib.ss_scan_rows.argtypes = [c_int, c_int, vp, c_float, c_int, vp, vp, vp, vp, vp, vp, vp, vp]
        lib.ss_scan_rows.restype = c_int
        lib.ss_scan_channel.argtypes = [vp, c_int, vp, vp, c_int, c_float, vp, vp]
        lib.ss_scan_channel.restype = c_int
    if hasattr(lib, "lm_measure"):      # and for level_meter.c (the RF backend's input level meter)
        lib.lm_measure.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_float, ctypes.c_void_p,
                                   ctypes.c_void_p]
        lib.lm_measure.restype = ctypes.c_int
    _lib = lib
    return lib


def available():
    try:
        load_library()
        return True
    except OSError:
        return False
