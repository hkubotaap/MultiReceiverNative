# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C channel bank (--c-chanbank): every channel's chain behind the PFB in one block.

The per-channel GNU Radio chain (squelch, x10 resampler, FM discriminator, DC
blocker, matched filter, Gardner symbol sync) cost ~7 blocks x 97 channels, one
scheduler thread each. ``chanbank.dll`` (core/rf/chanbank/chanbank.c) runs the
same stages, ported from GNU Radio 3.10.12, for all channels on a small worker
pool; this block hands it the PFB outputs and passes the symbols straight to the
sync-word correlator, so the correlator is no longer a flowgraph block either.
"""
import ctypes
import os

import numpy as np
from core.rf.gr_compat import gr

from core.pipeline.stall_probe import timed
from core.rf.native import available, load_library  # noqa: F401  (available re-exported)

THREADS_ENV = "STD_T98_CHANBANK_THREADS"
# 通話の頭の同期バースト探し (core/rf/sync_lookback.py): seconds of matched-filter
# output kept per channel (97 ch x 2.5 s at 62.5 kHz = 61 MB). It covers the
# preamble, the sync burst and the 0.1-0.45 s the timing loop needed to lock on
# the 2026-10-23 captures, plus the first detected frame and one batch. Weak
# stations' first frames are often missed: on the 2026-10-24 night dumps 4 of 14
# carriers had started 1.4-2.0 s before the search, outside the 1.5 s once used.
LOOKBACK_SECONDS = 2.5
LOOKBACK_ENV = "STD_T98_SYNC_LOOKBACK"   # "0" turns the search off
# 頭探しの診断 (only with STD_T98_LOOKBACK_DUMP=1): seconds of each channel's input
# IQ (PFB output, 6.25 kHz; 97 ch x 3 s = 15 MB) saved next to a failed search's samples. Longer than the
# matched-filter ring because the DC blocker and filters delay that one ~0.3 s.
IQ_LOOKBACK_SECONDS = 3.0
BAUD = 2400.0


def make_eye_monitor(dsp, correlators):
    """アイパターン (core/rf/eye_pattern.py) over ``dsp``'s matched-filter ring."""
    from core.rf.eye_pattern import EyeMonitor
    # With the call-head search off (STD_T98_SYNC_LOOKBACK=0) there is no ring: EyeMonitor
    # makes a short one the first time a channel is asked for, not at start.
    sources = [correlator.last_detect_at for correlator in correlators if hasattr(correlator, "last_detect_at")]
    return EyeMonitor(dsp, sources, getattr(correlators[0], "status_publisher", None))


def default_threads():
    value = os.environ.get(THREADS_ENV)
    if value:
        return max(1, int(value))
    return max(1, min(4, (os.cpu_count() or 2) // 2))


class ChannelDsp:
    """The compiled bank without GNU Radio: process(list of complex64 arrays) -> symbols."""

    def __init__(self, channels, interp, resampler_taps, squelch_db, squelch_alpha, demod_gain,
                 dc_length, rx_taps, sps, loop_bw, damping, ted_gain, max_deviation, threads=None):
        self._lib = load_library()
        self.channels = int(channels)
        self.sps = float(sps)
        rs = np.ascontiguousarray(np.real(np.asarray(resampler_taps, dtype=np.complex64)), dtype=np.float32)
        rx = np.ascontiguousarray(rx_taps, dtype=np.float32)
        # What cb_create gets, for the RF program's pipeline plan (std_t98_30ch_multi_rf_backend.pipeline_plan).
        self.plan = {"channels": self.channels, "interp": int(interp), "resampler_taps": rs.tolist(),
                     "squelch_db": float(squelch_db), "squelch_alpha": float(squelch_alpha),
                     "demod_gain": float(np.float32(demod_gain)), "dc_length": int(dc_length), "rx_taps": rx.tolist(),
                     "sps": float(sps), "loop_bw": float(loop_bw), "damping": float(damping),
                     "ted_gain": float(ted_gain), "max_deviation": float(max_deviation),
                     "threads": int(threads or default_threads())}
        self.enabled = [True] * self.channels
        c_float_p = ctypes.POINTER(ctypes.c_float)
        self._handle = self._lib.cb_create(
            self.channels, int(interp), rs.ctypes.data_as(c_float_p), len(rs),
            float(squelch_db), float(squelch_alpha), float(demod_gain), int(dc_length),
            rx.ctypes.data_as(c_float_p), len(rx),
            float(sps), float(loop_bw), float(damping), float(ted_gain), float(max_deviation),
            int(threads or default_threads()))
        if not self._handle:
            raise RuntimeError("chanbank: cb_create failed")
        self.threads = self._lib.cb_threads(self._handle)
        self._in_ptrs = (ctypes.c_void_p * self.channels)()
        self._out_ptrs = (ctypes.c_void_p * self.channels)()
        self._counts = np.zeros(self.channels, dtype=np.int32)
        self._out = None
        self.interp = int(interp)
        self.lookback_samples = 0
        self.iq_lookback_samples = 0

    def _output_room(self, n):
        # Symbols per call: n * interp / sps plus what was queued (< one FFT block).
        cap = int(n * self.interp / (self.sps - 0.1)) + 512
        if self._out is None or self._out.shape[1] < cap:
            self._out = np.zeros((self.channels, cap), dtype=np.float32)
            for index in range(self.channels):
                self._out_ptrs[index] = self._out[index].ctypes.data
        return self._out.shape[1]

    @timed("rf.dsp")
    def process(self, inputs, n=None):
        """inputs: one complex64 array per channel (equal lengths). Returns symbol arrays (copies)."""
        if n is None:
            n = len(inputs[0])
        keep = []
        for index in range(self.channels):
            data = inputs[index]
            if not (data.flags.c_contiguous and data.dtype == np.complex64):
                data = np.ascontiguousarray(data, dtype=np.complex64)
                keep.append(data)
            self._in_ptrs[index] = data.ctypes.data
        cap = self._output_room(n)
        # ctypes releases the GIL for the call; the C side splits channels over its threads.
        self._lib.cb_process(self._handle, self._in_ptrs, int(n), self._out_ptrs, cap,
                             self._counts.ctypes.data)
        counts = self._counts
        out = self._out
        return [out[index, :counts[index]].copy() for index in range(self.channels)]

    @property
    def symbol_matrix(self):
        """The last process() call's output rows (row i holds channel i's symbols first; the
        returned arrays are copies of them). Valid until the next process() call."""
        return self._out

    def set_threshold(self, squelch_db):
        self._lib.cb_set_threshold(self._handle, float(squelch_db))
        self.plan["squelch_db"] = float(squelch_db)

    def powers(self):
        """Each channel's mean input power (|x|^2) over the last process() call."""
        out = np.zeros(self.channels, dtype=np.float64)
        self._lib.cb_powers(self._handle, out.ctypes.data_as(ctypes.POINTER(ctypes.c_double)))
        return out

    def set_lookback(self, samples):
        """Keep each channel's last ``samples`` matched-filter outputs (0 = off); see lookback()."""
        if self._lib.cb_set_lookback(self._handle, int(samples)) != 0:
            raise MemoryError("chanbank: lookback ring allocation failed")
        self.lookback_samples = int(samples)

    def set_iq_lookback(self, samples):
        """Keep each channel's last ``samples`` input IQ samples (0 = off); see iq_lookback()."""
        if self._lib.cb_set_iq_lookback(self._handle, int(samples)) != 0:
            raise MemoryError("chanbank: IQ lookback ring allocation failed")
        self.iq_lookback_samples = int(samples)

    def iq_lookback(self, index):
        """The channel's kept input IQ (complex64, oldest first); valid between process() calls."""
        size = self.iq_lookback_samples
        if size <= 0:
            return np.zeros(0, dtype=np.complex64)
        out = np.empty(size, dtype=np.complex64)
        count = self._lib.cb_iq_lookback(self._handle, int(index),
                                         out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), size)
        return out[:count]

    def lookback(self, index):
        """The channel's kept matched-filter output (symbol sync input), oldest first.

        Valid between process() calls, i.e. while the symbols of the last call are handled.
        """
        size = self.lookback_samples
        if size <= 0:
            return np.zeros(0, dtype=np.float32)
        out = np.empty(size, dtype=np.float32)
        count = self._lib.cb_lookback(self._handle, int(index), out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                                      size)
        return out[:count]

    def lookback_tail(self, index, samples):
        """Only the newest ``samples`` of lookback() (アイパターン reads a short tail, not the 2.5 s ring)."""
        size = min(int(samples), self.lookback_samples)
        if size <= 0:
            return np.zeros(0, dtype=np.float32)
        out = np.empty(size, dtype=np.float32)
        count = self._lib.cb_lookback(self._handle, int(index), out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                                      size)
        return out[:count]

    def backlogs(self):
        """Per channel, demodulated samples not turned into symbols yet (cb_backlogs)."""
        out = np.zeros(self.channels, dtype=np.int32)
        self._lib.cb_backlogs(self._handle, out.ctypes.data_as(ctypes.POINTER(ctypes.c_int)))
        return out

    def pending(self, index):
        """Matched-filter outputs after the channel's last symbol (the newest end of lookback())."""
        return int(self._lib.cb_pending(self._handle, int(index)))

    def set_enabled(self, index, enabled):
        self._lib.cb_set_enabled(self._handle, int(index), 1 if enabled else 0)
        self.enabled[int(index)] = bool(enabled)

    def close(self):
        if self._handle:
            self._lib.cb_destroy(self._handle)
            self._handle = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def symbol_anchors(dsp, symbols_seen, counts, end_samples):
    """Per channel (index of the batch's last symbol, its time in input samples), or None
    for a channel without symbols in the batch.

    ``symbols_seen``: the correlator's count before the batch; ``end_samples``: input
    samples taken including this batch. The last symbol lies (backlog + sps - 3.5) /
    interp input samples before the end (frame_refine's ring mapping); counting from
    the batch's start instead was off by up to a matched-filter FFT block (0.3 frame).
    """
    lag = (dsp.backlogs() + dsp.sps - 3.5) / dsp.interp
    return [(seen + count - 1, float(end_samples - lag[index])) if count else None
            for index, (seen, count) in enumerate(zip(symbols_seen, counts))]


class ChannelBankSink(gr.sync_block):
    """PFB outputs in, frames out through the correlator's FramePacket transport."""

    def __init__(self, dsp, correlator, lookback_seconds=None):
        gr.sync_block.__init__(self, name="c_channel_bank", in_sig=[np.complex64] * dsp.channels, out_sig=[])
        self.dsp = dsp
        self.correlator = correlator
        self._enabled = [True] * dsp.channels
        if lookback_seconds is None:
            lookback_seconds = 0.0 if os.environ.get(LOOKBACK_ENV, "1") == "0" else LOOKBACK_SECONDS
        if lookback_seconds > 0 and hasattr(correlator, "lookback_source"):
            dsp.set_lookback(int(round(lookback_seconds * dsp.sps * BAUD)))
            # Called from work() below, between two process calls: the rings are stable.
            correlator.lookback_source = lambda index: (dsp.lookback(index), dsp.sps)
            if hasattr(correlator, "refine_source"):
                from core.rf.frame_refine import make_source
                correlator.refine_source = make_source(dsp, correlator.input_gain)
            from core.rf.sync_word_correlator import lookback_diagnostics_enabled
            if hasattr(correlator, "iq_source") and lookback_diagnostics_enabled():
                iq_rate = dsp.sps * BAUD / dsp.interp
                dsp.set_iq_lookback(int(round(IQ_LOOKBACK_SECONDS * iq_rate)))
                correlator.iq_source = lambda index: (dsp.iq_lookback(index), iq_rate)
        if hasattr(correlator, "power_source"):
            correlator.power_source = dsp.powers
        self.eye = make_eye_monitor(dsp, (correlator,))
        # 2台受信 (core/rf/diversity.py): told each batch's input sample count, so the
        # correlator's frames get a time on this receiver's sample clock.
        self.observer = None
        self._samples = 0

    @timed("chanbank")
    def work(self, input_items, output_items):
        return self.process_batch(input_items, len(input_items[0]))

    def process_batch(self, input_items, n):
        """One batch: ``n`` samples of each channel's channelizer output (``input_items``: one array per
        channel, longer than ``n`` is fine). The flowgraph's work() and the C front end both come here."""
        if n:
            observer = self.observer
            symbols = self.dsp.process(input_items, n)
            self._samples += n
            if observer is not None:
                observer.begin_batch(self.correlator, symbol_anchors(
                    self.dsp, self.correlator.symbols_seen, [len(s) for s in symbols], self._samples))
            # The rows the symbols were copied from: the C scan reads them without a per-channel address.
            self.correlator.symbol_matrix = getattr(self.dsp, "symbol_matrix", None)
            try:
                self.correlator.process_symbols(symbols)
            finally:
                self.correlator.symbol_matrix = None
            if observer is not None:
                observer.end_batch(self.correlator, float(self._samples))
            if self.eye is not None:
                self.eye.update()   # between process calls: the rings are stable
        return n

    def set_eye_channels(self, channels, include_idle=False):
        if self.eye is None:
            return False
        self.eye.set_channels(channels, include_idle)
        return True

    def set_squelch_threshold(self, squelch_db):
        self.dsp.set_threshold(squelch_db)

    def set_channel_enabled(self, index, enabled):
        self._enabled[index] = bool(enabled)
        self.dsp.set_enabled(index, enabled)

    def channel_enabled(self, index):
        return self._enabled[index]
