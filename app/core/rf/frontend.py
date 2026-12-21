# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The wideband front end in C (core/rf/chanbank/frontend.c): LO rotator, rational resampler,
IQ DC correction and the PFB channelizer, which the flowgraph ran as ~10 GNU Radio blocks.

No GNU Radio import here. core/rf/frontend_block.py puts it into a flowgraph; the tests check it
against the GNU Radio blocks it replaces.
"""
import ctypes

import numpy as np

from core.rf.native import load_library

_float_p = ctypes.POINTER(ctypes.c_float)
_int_p = ctypes.POINTER(ctypes.c_int)


def available():
    try:
        return hasattr(load_library(), "fe_create")
    except OSError:
        return False


class FrontEnd:
    """rotator -> resampler -> DC correction -> channelizer, streaming (any chunking gives the same samples).

    ``interp`` / ``decim`` / ``resampler_taps``: the resampler (1 / 1: input already at the channelizer's
    rate, as from a recording or a remote receiver). ``phase_inc``: rotator radians per sample (None: none).
    ``channel_map``: the FFT bin of each output channel.
    """

    def __init__(self, nfft, pfb_taps, interp, decim, resampler_taps, phase_inc, channel_map, correct=True):
        self._lib = load_library()
        if not hasattr(self._lib, "fe_create"):
            raise OSError("chanbank.dll has no fe_create; rebuild it with build_chanbank.bat")
        taps = np.ascontiguousarray(pfb_taps, dtype=np.float32)
        rs = np.ascontiguousarray(resampler_taps if resampler_taps is not None and len(resampler_taps) else [0.0],
                                  dtype=np.float32)
        bins = np.ascontiguousarray(channel_map, dtype=np.intc)
        # What fe_create gets, for the RF program's pipeline plan (std_t98_30ch_multi_rf_backend.pipeline_plan).
        self.plan = {"nfft": int(nfft), "pfb_taps": taps.tolist(), "interp": int(interp), "decim": int(decim),
                     "resampler_taps": rs.tolist(), "phase_inc": None if phase_inc is None else float(phase_inc),
                     "channel_map": bins.tolist(), "correct": bool(correct)}
        self.nfft = int(nfft)
        self.channels = len(bins)
        self.interp, self.decim = int(interp), int(decim)
        self._handle = self._lib.fe_create(
            self.nfft, taps.ctypes.data_as(_float_p), len(taps), self.interp, self.decim,
            rs.ctypes.data_as(_float_p), len(rs), 0 if phase_inc is None else 1, float(phase_inc or 0.0),
            self.channels, bins.ctypes.data_as(_int_p), 1 if correct else 0)
        if not self._handle:
            raise MemoryError("frontend: fe_create failed")

    def max_input(self, out_capacity):
        """The largest input chunk whose output always fits in ``out_capacity`` samples."""
        return int(self._lib.fe_max_input(self._handle, int(out_capacity)))

    def max_steps(self, max_samples):
        """Channelizer steps (samples per channel) one chunk of at most ``max_samples`` outputs can give."""
        return int(self._lib.fe_max_steps(self._handle, int(max_samples)))

    def set_phase_inc(self, phase_inc):
        self._lib.fe_set_phase_inc(self._handle, float(phase_inc))

    def set_correct(self, enabled):
        self._lib.fe_set_correct(self._handle, 1 if enabled else 0)

    def set_channel_map(self, channel_map):
        bins = np.ascontiguousarray(channel_map[:self.channels], dtype=np.intc)
        self._lib.fe_set_map(self._handle, bins.ctypes.data_as(_int_p), len(bins))

    def process(self, chunk, resampled, corrected, channels):
        """Run one chunk. ``chunk``: complex64 in. ``resampled`` / ``corrected``: complex64 out buffers
        (the stream before and after the DC correction). ``channels``: complex64 (channels, capacity),
        C-contiguous; the channelizer's steps go to its first columns. Returns (samples, steps)."""
        steps = ctypes.c_int(0)
        count = self._lib.fe_process(
            self._handle, chunk.ctypes.data_as(_float_p), len(chunk),
            resampled.ctypes.data_as(_float_p), corrected.ctypes.data_as(_float_p), len(resampled),
            channels.ctypes.data_as(_float_p), channels.shape[1], ctypes.byref(steps))
        if count < 0:
            raise ValueError("frontend: output buffer too small (use max_input / max_steps)" if count == -1
                             else "frontend: out of memory")
        return count, steps.value

    def close(self):
        handle, self._handle = self._handle, None
        if handle:
            self._lib.fe_destroy(handle)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
