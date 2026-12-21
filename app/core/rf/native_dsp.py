# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The streaming filters of the DQPSK branches without GNU Radio (core/rf/chanbank/streamdsp.c).

They have the GNU Radio blocks' names and methods (``work``, ``set_center_freq``, ``taps``) so the
branches are built the same way with either; core/rf/native_flow.py runs them.
"""
import ctypes

import numpy as np

from core.rf import native_firdes
from core.rf.native import load_library

_float_p = ctypes.POINTER(ctypes.c_float)


def available():
    try:
        return hasattr(load_library(), "sd_xl_create")
    except OSError:
        return False


class FreqXlatingFIR:
    """filter.freq_xlating_fir_filter_ccc(decimation, taps, center_freq, sampling_freq): the band at
    ``center_freq`` moves to 0 Hz, a low-pass FIR, every ``decimation``-th sample kept."""
    _n_in = _n_out = 1          # one stream in, one out (core/rf/native_flow.py sizes the outputs from these)

    def __init__(self, decimation, taps, center_freq, sampling_freq):
        self._lib = load_library()
        self._handle = None
        self.active = None          # a callable: False means nobody reads the output, so skip the work
        self.decimation = int(decimation)
        self.native_ratio = 1.0 / self.decimation
        taps = np.ascontiguousarray(np.real(np.asarray(taps)), dtype=np.float32)
        self._handle = self._lib.sd_xl_create(self.decimation, taps.ctypes.data_as(_float_p), len(taps),
                                              float(center_freq), float(sampling_freq))
        if not self._handle:
            raise MemoryError("sd_xl_create failed")

    def set_center_freq(self, center_freq):
        self._lib.sd_xl_set_center(self._handle, float(center_freq))

    def work(self, input_items, output_items):
        if self.active is not None and not self.active():
            return 0
        x = np.ascontiguousarray(input_items[0], dtype=np.complex64)
        out = output_items[0]
        count = self._lib.sd_xl_process(self._handle, x.ctypes.data_as(_float_p), len(x),
                                        out.ctypes.data_as(_float_p), len(out))
        if count < 0:
            raise ValueError("freq_xlating_fir: output buffer too small" if count == -1 else "out of memory")
        return count

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            self._lib.sd_xl_destroy(handle)


class RationalResampler:
    """filter.rational_resampler_ccc(interpolation, decimation, taps=[], fractional_bw=0)."""
    _n_in = _n_out = 1

    def __init__(self, interpolation, decimation, taps=None, fractional_bw=0):
        self._lib = load_library()
        self._handle = None
        self.active = None          # a callable: False means nobody reads the output, so skip the work
        self.interpolation, self.decimation = int(interpolation), int(decimation)
        self.native_ratio = self.interpolation / self.decimation
        if taps is not None and len(taps):
            self._taps = native_firdes.pad_to_multiple(np.real(np.asarray(taps)), self.interpolation)
        else:
            self._taps = native_firdes.design_resampler_filter(self.interpolation, self.decimation, fractional_bw)
        taps32 = np.ascontiguousarray(self._taps, dtype=np.float32)
        self._handle = self._lib.sd_rs_create(self.interpolation, self.decimation,
                                              taps32.ctypes.data_as(_float_p), len(taps32))
        if not self._handle:
            raise MemoryError("sd_rs_create failed")

    def taps(self):
        """The taps as the GNU Radio block holds them (padded to a multiple of the interpolation), complex."""
        return self._taps.astype(np.complex128)

    def work(self, input_items, output_items):
        if self.active is not None and not self.active():
            return 0
        x = np.ascontiguousarray(input_items[0], dtype=np.complex64)
        out = output_items[0]
        count = self._lib.sd_rs_process(self._handle, x.ctypes.data_as(_float_p), len(x),
                                        out.ctypes.data_as(_float_p), len(out))
        if count < 0:
            raise ValueError("rational_resampler: output buffer too small" if count == -1 else "out of memory")
        return count

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            self._lib.sd_rs_destroy(handle)
