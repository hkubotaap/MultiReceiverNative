# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Low-rate wideband spectrum for the GUI, measured on the channelizer input."""
import base64
import time

import numpy as np
from core.pipeline.stall_probe import timed
from core.rf import sdr_overflow

# 195 Hz bins at 800 kS/s: 32 points per 6.25 kHz channel for zoomed table columns.
FFT_SIZE = 4096
UPDATE_SECONDS = 0.1
MAX_SEGMENTS = 8


def measure(samples, fft_size=FFT_SIZE, max_segments=MAX_SEGMENTS):
    """Welch-averaged power per bin in dBFS, DC centred; None if too few samples."""
    segments = min(len(samples) // fft_size, max_segments)
    if not segments:
        return None
    window = np.blackman(fft_size).astype(np.float32)
    block = np.asarray(samples[-segments * fft_size:], dtype=np.complex64).reshape(segments, fft_size)
    power = np.mean(np.abs(np.fft.fft(block * window, axis=1)) ** 2, axis=0)
    # A full-scale complex tone in one bin reads 0 dBFS.
    power /= float(np.sum(window)) ** 2
    return np.fft.fftshift(10 * np.log10(np.maximum(power, 1e-20))).astype(np.float32)


def encode(db, sequence, center_hz, sample_rate, count=None, at=None, squelch_db=None, overflows=None):
    state = {"seq": sequence, "center_hz": float(center_hz), "rate": float(sample_rate),
             "bins": base64.b64encode(db.astype("<f2").tobytes()).decode("ascii")}
    if squelch_db is not None:
        # The squelch threshold the channels use now (dB of a PFB channel's sample power,
        # after the gain tracking in the RF backend); the GUI draws it over the spectrum.
        state["squelch_db"] = float(squelch_db)
    if count is not None:
        # Samples processed so far and when (time.monotonic, shared by the processes on
        # one machine): the GUI's 処理状況モニタ compares them with the sample rate to
        # see whether the flowgraph keeps up with the SDR (app/perf_monitor.py).
        state["count"] = int(count)
        state["t"] = float(at)
    if overflows is not None:
        # SDR driver overflows ("O") so far: lost samples with none were lost before the driver.
        state["ovf"] = int(overflows)
    return state


def decode(state):
    """dB array from a published spectrum state; ValueError when malformed."""
    try:
        db = np.frombuffer(base64.b64decode(state["bins"], validate=True), dtype="<f2").astype(np.float32)
        center, rate = float(state["center_hz"]), float(state["rate"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid spectrum state") from exc
    if not 16 <= len(db) <= 65536 or not np.all(np.isfinite(db)) or not rate > 0:
        raise ValueError("Invalid spectrum state")
    return db, center, rate


def make_tap(center_hz, sample_rate, publisher):
    """GNU Radio sink publishing ``{"spectrum": ...}`` status every UPDATE_SECONDS."""
    from core.rf.gr_compat import gr

    class SpectrumTap(gr.sync_block):
        def __init__(self):
            gr.sync_block.__init__(self, name="spectrum_tap", in_sig=[np.complex64], out_sig=[])
            self.next_at = 0.0
            self.sequence = 0
            self.publisher = publisher
            self.pending = []
            self.pending_count = 0
            self.center_hz = center_hz   # moved by a live band switch
            # listener(db, sample_rate, monotonic_now) per frame; the DQPSK scan's detector.
            self.listeners = []
            self.processed = 0   # every sample through the channelizer input (one add per call)
            self.squelch_db = None   # set by the RF backend's _apply_squelch; None = no squelch here

        @timed("spectrum")
        def work(self, input_items, output_items):
            samples = input_items[0]
            now = time.monotonic()
            self.processed += len(samples)
            # Most calls only count samples; the FFT runs ~10 times a second.
            # Collect across calls when the scheduler hands over small buffers.
            if now >= self.next_at:
                self.pending.append(samples[-FFT_SIZE * MAX_SEGMENTS:].copy())
                self.pending_count += len(self.pending[-1])
                if self.pending_count >= FFT_SIZE * MAX_SEGMENTS or (
                        self.pending_count >= FFT_SIZE and now >= self.next_at + UPDATE_SECONDS):
                    db = measure(np.concatenate(self.pending))
                    self.pending, self.pending_count = [], 0
                    self.publisher.publish(payload_dict={"spectrum": encode(
                        db, self.sequence, self.center_hz, sample_rate, self.processed, now,
                        self.squelch_db, sdr_overflow.overflow_count())})
                    for listener in self.listeners:
                        listener(db, sample_rate, now)
                    self.sequence += 1
                    self.next_at = now + UPDATE_SECONDS
            return len(samples)

        def stop(self):
            self.publisher.close()
            return True

    return SpectrumTap()


LEVEL_HALF_WIDTH_HZ = 2400.0


def channel_levels(db, center, rate, frequencies, half_width_hz=LEVEL_HALF_WIDTH_HZ):
    """Mean power (dB) of each frequency's central band from a DC-centred spectrum."""
    db = np.asarray(db, dtype=np.float64)
    size = len(db)
    cumulative = np.concatenate(([0.0], np.cumsum(10 ** (db / 10))))
    start = center - rate / 2
    lo = np.clip(np.round((np.asarray(frequencies) - half_width_hz - start) / rate * size).astype(int), 0, size)
    hi = np.clip(np.round((np.asarray(frequencies) + half_width_hz - start) / rate * size).astype(int) + 1, 0, size)
    count = np.maximum(hi - lo, 1)
    return 10 * np.log10(np.maximum((cumulative[hi] - cumulative[lo]) / count, 1e-20))
