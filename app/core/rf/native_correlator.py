# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The sync-word correlator in C (core/rf/chanbank/rf_correlator.c) behind SyncWordCorrelator's interface.

What the C channel bank's sink (ChannelBankSink) uses of the correlator -- process_symbols, symbols_seen,
symbol_matrix, request_reset, set_threshold_ratio -- with the frames going to the same transport and the debug
texts to the same status publisher. It takes its settings, transport, publisher, clock, power source and ghost
plan from a SyncWordCorrelator (SSE mode) built as usual, and with ``dsp`` (the C channel bank, its lookback
ring set) re-extracts frames as frame_refine.make_source does, reads a transmission's earlier slots back (the
backfill) and searches a call's head for its sync burst (the call-head search with the burst combiner). Not
in C: the call-head search's diagnostics files (STD_T98_LOOKBACK_DIAGNOSTICS).
"""
import ctypes
import json
import os

import numpy as np

from core.rf.native import load_library

_SEND = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
_PUBLISH = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
_MONOTONIC = ctypes.CFUNCTYPE(ctypes.c_double, ctypes.c_void_p)
_MONOTONIC_NS = ctypes.CFUNCTYPE(ctypes.c_longlong, ctypes.c_void_p)


def _bind(lib):
    vp = ctypes.c_void_p
    lib.rc_create.restype = vp
    lib.rc_create.argtypes = [ctypes.c_int, vp, ctypes.c_int, ctypes.c_double, ctypes.c_float, ctypes.c_int]
    lib.rc_set_callbacks.argtypes = [vp, _SEND, _PUBLISH, _MONOTONIC, _MONOTONIC_NS, vp]
    lib.rc_set_ghost_plan.argtypes = [vp, ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double,
                                      ctypes.c_double, ctypes.c_int]
    lib.rc_set_bank.argtypes = [vp, vp, ctypes.c_double, ctypes.c_int, ctypes.c_double, ctypes.c_int]
    lib.rc_set_bank.restype = ctypes.c_int
    lib.rc_set_backfill.argtypes = [vp, ctypes.c_int]
    lib.rc_set_lookback.argtypes = [vp, ctypes.c_int]
    lib.rc_set_lookback.restype = ctypes.c_int
    lib.rc_request_reset.argtypes = [vp]
    lib.rc_set_threshold_ratio.argtypes = [vp, ctypes.c_double]
    lib.rc_symbols_seen.argtypes = [vp, vp]
    lib.rc_stats.argtypes = [vp, vp, vp]
    lib.rc_process.argtypes = [vp, vp, vp, vp]
    lib.rc_process.restype = ctypes.c_int
    lib.rc_destroy.argtypes = [vp]
    return lib


class NativeCorrelator:
    def __init__(self, reference, dsp=None, live=False):
        if reference.detection_mode != "sse":
            raise ValueError("the C correlator has the SSE detection only")
        self.lib = lib = _bind(load_library())
        self.channel_count = reference.channel_count
        self.input_gain = reference.input_gain
        self.transport = reference.transport
        self.status_publisher = reference.status_publisher
        self.clock = reference.clock
        self.power_source = reference.power_source
        self.ghost_plan = reference.ghost_plan
        self.symbol_matrix = None
        # set by the channel bank; step 1 does not use them
        self.lookback_source = self.refine_source = self.iq_source = None
        word = np.ascontiguousarray(reference.sync_word, dtype=np.float32)
        self._handle = lib.rc_create(self.channel_count, word.ctypes.data, len(word), reference.threshold_ratio,
                                     self.input_gain, int(reference.flywheel_probe))
        if not self._handle:
            raise MemoryError("rc_create failed")
        self._callbacks = (
            _SEND(lambda data, size, _c: int(bool(self.transport.send(ctypes.string_at(data, size))))),
            _PUBLISH(self._publish),
            _MONOTONIC(lambda _c: float(self.clock.monotonic())),
            _MONOTONIC_NS(lambda _c: int(self.clock.monotonic_ns())),
        )
        lib.rc_set_callbacks(self._handle, *self._callbacks, None)
        self.dsp = dsp
        if dsp is not None and getattr(dsp, "lookback_samples", 0) > 0:
            refine = os.environ.get("STD_T98_FRAME_REFINE", "1") != "0"
            if lib.rc_set_bank(self._handle, dsp._handle, float(dsp.sps), int(dsp.lookback_samples),
                               float(reference.input_gain), int(refine)) != 0:
                raise MemoryError("rc_set_bank failed")
            lib.rc_set_backfill(self._handle, int(os.environ.get("STD_T98_BACKFILL", "1") != "0"))
            # the call-head search, as the reference has it (ChannelBankSink sets lookback_source with the ring)
            if lib.rc_set_lookback(self._handle, int(reference.lookback_source is not None)) != 0:
                raise MemoryError("rc_set_lookback failed")
        self._plan = None
        # live: in place of ``reference`` in the receiver. Its lists the monitors hold (last_detect_at for the
        # eye pattern, frequency error, DQPSK scan and unknown signals; sync_detect_count for the frequency
        # error and auto gain) get the C values after every batch, its ghost plan is followed, and its
        # request_reset (band switch) resets the C correlator too.
        self.reference = reference if live else None
        if live:
            original_reset = reference.request_reset

            def request_reset():
                original_reset()
                self.request_reset()
            reference.request_reset = request_reset
        self._last_detect = np.zeros(self.channel_count, dtype=np.float64)
        self._detect_count = np.zeros(self.channel_count, dtype=np.int64)
        self._seen = np.zeros(self.channel_count, dtype=np.int64)
        self._pointers = np.zeros(self.channel_count, dtype=np.uintp)
        self._counts = np.zeros(self.channel_count, dtype=np.intc)

    def set_clock(self, clock):
        """Another clock (a replay's); the next debug report is due one interval from its time."""
        self.clock = clock
        self.lib.rc_set_callbacks(self._handle, *self._callbacks, None)

    def _publish(self, channel_id, text, size, _context):
        payload = json.loads(ctypes.string_at(text, size))
        if channel_id:
            self.status_publisher.publish(channel_id=channel_id, payload_dict=payload)
        else:
            self.status_publisher.publish(payload_dict=payload)

    @property
    def symbols_seen(self):
        self.lib.rc_symbols_seen(self._handle, self._seen.ctypes.data)
        return self._seen.tolist()

    def request_reset(self):
        self.lib.rc_request_reset(self._handle)

    def set_threshold_ratio(self, ratio):
        if not np.isfinite(ratio) or ratio <= 0:
            raise ValueError("Sync threshold ratio must be positive and finite")
        self.lib.rc_set_threshold_ratio(self._handle, float(ratio))

    def _sync_plan(self):
        plan = self.ghost_plan
        if plan is self._plan:
            return
        self._plan = plan
        if plan is None:
            self.lib.rc_set_ghost_plan(self._handle, 0, 0.0, 0.0, 0.0, 0.0, self.channel_count)
            return
        self.lib.rc_set_ghost_plan(
            self._handle, 1, float(plan.get("spur_step_hz") or 0.0), float(plan.get("spacing_hz") or 0.0),
            float(plan.get("center_index", self.channel_count // 2)), float(plan.get("lo_channels", 0.0)),
            int(plan.get("num_channels", self.channel_count)))

    def process_symbols(self, symbols):
        if self.reference is not None:
            self.ghost_plan = self.reference.ghost_plan
        self._sync_plan()
        keep = []
        for index in range(self.channel_count):
            data = symbols[index]
            if not (isinstance(data, np.ndarray) and data.dtype == np.float32 and data.flags.c_contiguous):
                data = np.ascontiguousarray(data, dtype=np.float32)
                keep.append(data)
            self._pointers[index] = data.ctypes.data if len(data) else 0
            self._counts[index] = len(data)
        power = None
        if self.power_source is not None:
            try:
                power = np.ascontiguousarray(self.power_source(), dtype=np.float64)
            except Exception:
                power = None
            if power is not None and len(power) != self.channel_count:
                power = None
        if self.lib.rc_process(self._handle, self._pointers.ctypes.data, self._counts.ctypes.data,
                               None if power is None else power.ctypes.data) != 0:
            raise MemoryError("rc_process failed")
        del keep
        if self.reference is not None:
            self.lib.rc_stats(self._handle, self._last_detect.ctypes.data, self._detect_count.ctypes.data)
            self.reference.last_detect_at[:] = self._last_detect.tolist()
            self.reference.sync_detect_count[:] = self._detect_count.tolist()
            self.reference.symbols_seen[:] = self.symbols_seen

    def close(self):
        if self._handle:
            self.lib.rc_destroy(self._handle)
            self._handle = None

    def stop(self):
        self.transport.close()
        self.status_publisher.close()
        return True


SHADOW_ENV = "STD_T98_RF_SHADOW"
SHADOW_LOG_INTERVAL_SEC = 60.0
SHADOW_MAX_LOGGED = 20


class _Frozen:
    """One time per batch for both correlators: time.monotonic(_ns) when the batch started."""

    def __init__(self):
        self.seconds, self.ns = 0.0, 0

    def set(self, seconds, ns):
        self.seconds, self.ns = seconds, ns

    def monotonic(self):
        return self.seconds

    def monotonic_ns(self):
        return self.ns


class _Recorder:
    """A transport / status publisher that notes what it is given and passes it on to the one it wraps
    (a transport's answers go to ``answers``)."""

    def __init__(self, notes, kind, inner=None, answers=None):
        self.notes, self.kind, self.inner, self.answers = notes, kind, inner, answers

    def send(self, payload):
        self.notes.append((self.kind, bytes(payload)))
        answer = self.inner.send(payload) if self.inner is not None else True
        if self.answers is not None:
            self.answers.append(bool(answer))
        return answer

    def publish(self, channel_id=0, payload_dict=None):
        text = json.dumps(payload_dict or {}, separators=(",", ":"), ensure_ascii=True)
        self.notes.append((self.kind, f"{channel_id}:{text}"))
        if self.inner is None:
            return True
        return self.inner.publish(channel_id=channel_id, payload_dict=payload_dict)

    def close(self):
        if self.inner is not None:
            self.inner.close()


class CorrelatorShadow:
    """STD_T98_RF_SHADOW=1: the C correlator beside the live Python one, on the same batches.

    Both get one frozen clock per batch (so their frame times and per-second limits agree), the C one reads
    the same channel bank rings right after the Python one (they do not change between process calls), and
    every frame packet and status text both produce is compared. Only the Python correlator's output leaves;
    the C one is told the transport's answer to each frame the Python one sent. Counts go to
    %TEMP%/std-t98-rf-shadow.log once a minute, with the first differences in full.
    """

    def __init__(self, reference, dsp, log_path=None):
        import tempfile
        import time
        from pathlib import Path
        self._time = time
        self.reference = reference
        self.path = Path(log_path) if log_path else Path(tempfile.gettempdir()) / "std-t98-rf-shadow.log"
        self.clock = _Frozen()
        self.clock.set(time.monotonic(), time.monotonic_ns())
        reference.clock = self.clock
        reference.next_debug_report_at = self.clock.monotonic() + 1.0   # RF_DEBUG_REPORT_INTERVAL_SEC, as the C side
        self.python_notes, self.native_notes, self.answers = [], [], []
        reference.transport = _Recorder(self.python_notes, "frame", reference.transport, self.answers)
        reference.status_publisher = _Recorder(self.python_notes, "status", reference.status_publisher)
        self.native = NativeCorrelator(reference, dsp)
        self.native.transport = _AnsweredRecorder(self.native_notes, self.answers)
        self.native.status_publisher = _Recorder(self.native_notes, "status")
        self.counts = {"batches": 0, "frames": 0, "status": 0, "differences": 0}
        self.logged = 0
        self.next_log_at = time.monotonic() + SHADOW_LOG_INTERVAL_SEC
        self._write("start")
        original_reset = reference.request_reset

        def request_reset():
            original_reset()
            self.native.request_reset()
        reference.request_reset = request_reset

    def __getattr__(self, name):          # everything else is the Python correlator's (symbols_seen, ...)
        return getattr(self.reference, name)

    @property
    def symbol_matrix(self):
        return self.reference.symbol_matrix

    @symbol_matrix.setter
    def symbol_matrix(self, value):
        self.reference.symbol_matrix = value

    def process_symbols(self, symbols):
        time = self._time
        self.clock.set(time.monotonic(), time.monotonic_ns())
        self.python_notes.clear()
        self.native_notes.clear()
        self.answers.clear()
        self.reference.process_symbols(symbols)
        self.native.ghost_plan = self.reference.ghost_plan
        self.native.process_symbols(symbols)
        self.counts["batches"] += 1
        self.counts["frames"] += sum(1 for kind, _ in self.python_notes if kind == "frame")
        self.counts["status"] += sum(1 for kind, _ in self.python_notes if kind == "status")
        if self.python_notes != self.native_notes:
            self.counts["differences"] += 1
            if self.logged < SHADOW_MAX_LOGGED:
                self.logged += 1
                show = lambda notes: [[k, v.hex() if isinstance(v, bytes) else v] for k, v in notes]
                self._write(json.dumps({"difference": self.counts["batches"], "python": show(self.python_notes),
                                        "c": show(self.native_notes)}))
        if time.monotonic() >= self.next_log_at:
            self.next_log_at = time.monotonic() + SHADOW_LOG_INTERVAL_SEC
            self._write(" ".join(f"{k}={v}" for k, v in self.counts.items()))

    def _write(self, line):
        try:
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(f"{self._time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        except OSError:
            pass


class _AnsweredRecorder:
    """The C correlator's transport in the shadow check: notes each frame and answers as the live transport
    answered the Python correlator's frame at the same place (True beyond them)."""

    def __init__(self, notes, answers):
        self.notes, self.answers = notes, answers

    def send(self, payload):
        index = sum(1 for kind, _ in self.notes if kind == "frame")
        self.notes.append(("frame", bytes(payload)))
        return self.answers[index] if index < len(self.answers) else True

    def close(self):
        pass
