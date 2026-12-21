# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C front end (core/rf/frontend.py) as a flowgraph block.

Raw IQ in (the SDR's rate, or the channelizer's rate for a recording / remote receiver). Two streams
out, both at the channelizer's rate, like the GNU Radio blocks it replaces:
  port 0  after the DC correction -- what the spectrum, the frequency-error monitor, the DQPSK
          branches and the unknown-signal marks read (``tb._correct_iq`` is this block);
  port 1  before it -- what the IQ recording saves.
The channelizer's output goes straight to the channel bank (``bank.process_batch``): no stream
per channel, no GNU Radio block between them.

With ``radio`` (the SDR's core.rf.sdr_source.RingSource) the block has no input: it reads the radio's
sample ring itself, a batch at a time, so the ring's reader is no Python block of its own.
"""
import sys
import threading
import traceback

import numpy as np
from core.rf.gr_compat import gr

from core.pipeline import stall_probe
from core.pipeline.stall_probe import timed
from core.rf.frontend import FrontEnd


class FrontEndBlock(gr.basic_block):
    def __init__(self, nfft, pfb_taps, interp, decim, resampler_taps, phase_inc, channel_map, input_rate,
                 correct=True, batch_seconds=0.05, radio=None):
        gr.basic_block.__init__(self, name="c_frontend", in_sig=None if radio is not None else [np.complex64],
                                out_sig=[np.complex64, np.complex64])
        self.radio = radio
        self.failure = None
        self.frontend = FrontEnd(nfft, pfb_taps, interp, decim, resampler_taps, phase_inc, channel_map, correct)
        self.bank = None                      # set by the backend once the bank exists
        # The radio's input level meter (the backend's _InputLevelMeter) when it reads this block's
        # input: each chunk taken is measured here instead of in a flowgraph block of its own.
        self.level_meter = None
        # Blocks reading the corrected stream that this block calls itself (the spectrum, the
        # frequency-error monitor): work([corrected batch], []) after each batch, in order.
        self.taps = []
        self.enabled = bool(correct)
        self.channels = len(channel_map)
        self.interp, self.decim = int(interp), int(decim)
        # One batch is about batch_seconds of input: the bank's per-call cost is mostly fixed, so
        # many tiny batches would cost more Python time than they gain in latency.
        self.batch_in = max(int(input_rate * batch_seconds), 64)
        self.input_rate = float(input_rate)
        self.batch_out = int(self.batch_in * self.interp / self.decim) + 8
        self._grid = np.empty((self.channels, self.frontend.max_steps(self.batch_out)), dtype=np.complex64)
        self._lock = threading.Lock()
        self._queued, self._queued_count = [], 0
        # The scheduler must not call work() for a few spare samples of room: with nothing to do the
        # block would return 0 and be called again at once (thousands of times a second, a core's worth
        # of CPU). One batch of room, or no call.
        self.set_output_multiple(self.batch_out)
        self.set_min_output_buffer(2 * self.batch_out)
        self._radio_buffer = np.empty(self.batch_in, dtype=np.complex64) if radio is not None else None

    # -- controls (any thread) ---------------------------------------------------------------------
    def set_enabled(self, enabled):
        with self._lock:
            self.enabled = bool(enabled)
            self.frontend.set_correct(self.enabled)

    def set_phase_inc(self, phase_inc):
        with self._lock:
            self.frontend.set_phase_inc(phase_inc)

    def set_channel_map(self, channel_map):
        with self._lock:
            self.frontend.set_channel_map(list(channel_map)[:self.channels])

    # -- the flowgraph -------------------------------------------------------------------------------
    def forecast(self, noutput_items, ninputs):
        return [max(1, min(self.batch_in, self.frontend.max_input(noutput_items)))]

    def general_work(self, input_items, output_items):
        if self.radio is not None:
            return self._radio_work(output_items)
        return self._stream_work(input_items, output_items)

    @timed("chanbank")
    def _stream_work(self, input_items, output_items):
        samples = input_items[0]
        resampled, corrected = output_items[1], output_items[0]
        room = min(len(resampled), len(corrected))
        count_in = min(len(samples), self.batch_in, self.frontend.max_input(room))
        if count_in <= 0:
            return 0
        produced, steps = self._run(samples[:count_in], resampled[:room], corrected[:room])
        self.consume_each(count_in)
        if steps and self.bank is not None:
            self.bank.process_batch(self._grid, steps)
        self._feed_taps(corrected[:produced])
        return produced

    @timed("chanbank")
    def feed(self, _port, chunk):
        """The native runtime (core/rf/native_flow.py): input comes in the pieces the source reads; run it in
        batches. Returns [(port, chunk)] for the readers of the corrected and the uncorrected stream."""
        self._queued.append(chunk)
        self._queued_count += len(chunk)
        outputs = []
        while self._queued_count >= self.batch_in:
            data = self._queued[0] if len(self._queued) == 1 else np.concatenate(self._queued)
            batch, rest = data[:self.batch_in], data[self.batch_in:]
            self._queued, self._queued_count = ([rest] if len(rest) else []), len(rest)
            resampled = np.empty(self.batch_out, dtype=np.complex64)
            corrected = np.empty(self.batch_out, dtype=np.complex64)
            produced, steps = self._run(batch, resampled, corrected)
            if steps and self.bank is not None:
                self.bank.process_batch(self._grid, steps)
            self._feed_taps(corrected[:produced])
            outputs.append((0, corrected[:produced]))
            outputs.append((1, resampled[:produced]))
        return outputs

    # how long a read waits for a batch (the radio delivers one every batch_seconds)
    RADIO_TIMEOUT_MS = 200

    def _radio_work(self, output_items):
        """Source mode: up to a batch from the radio's ring (what fits the output), then the front end.
        Ends the flowgraph (-1) when the radio stops, as RingSource.work does."""
        resampled, corrected = output_items[1], output_items[0]
        room = min(len(resampled), len(corrected))
        want = min(self.batch_in, self.frontend.max_input(room))
        if want <= 0:
            return 0
        device = self.radio.device
        buffer = self._radio_buffer[:want]
        count = device.read(buffer, want, self.RADIO_TIMEOUT_MS)
        if stall_probe.ENABLED:             # 処理状況モニタ: how far behind the ring is, and the overflows so far
            stats = device.stats()
            stall_probe.note_max("sdr_ring_ms", 1000.0 * stats["waiting"] / max(device.sample_rate, 1.0))
            stall_probe.note_max("sdr_overflows", stats["overflows"])
        if count < 0:
            if self.failure is None:
                self.failure = device.failure()
                if self.failure:
                    print(f"SDR stopped: {self.failure}", file=sys.stderr, flush=True)
            return -1
        if count == 0:
            return 0
        return self._process_read(buffer[:count], resampled[:room], corrected[:room])

    @timed("chanbank")
    def _process_read(self, samples, resampled, corrected):
        """The batch read from the radio through the front end, the bank and the taps (timed apart
        from the wait for the radio, which is no processing)."""
        produced, steps = self._run(samples, resampled, corrected)
        if steps and self.bank is not None:
            self.bank.process_batch(self._grid, steps)
        self._feed_taps(corrected[:produced])
        return produced

    def start(self):
        if self.radio is not None:
            self.radio.start()
        return True

    def _feed_taps(self, corrected):
        """Hand the batch to each tap as its flowgraph input would have. A tap that fails is
        reported once and dropped: reception goes on (as a failed block's would not)."""
        if not len(corrected):
            return
        for tap in list(self.taps):
            try:
                tap.work([corrected], [])
            except Exception:
                traceback.print_exc()
                print(f"{type(tap).__name__} failed and stops reading the corrected stream", flush=True)
                self.taps.remove(tap)

    def stop(self):
        """The taps (and in source mode the radio) are no flowgraph blocks: stop them with this one."""
        if self.radio is not None:
            try:
                self.radio.stop()
            except Exception:
                traceback.print_exc()
        for tap in self.taps:
            try:
                tap.stop()
            except Exception:
                traceback.print_exc()
        return True

    @timed("rf.frontend")
    def _run(self, chunk, resampled, corrected):
        meter = self.level_meter
        if meter is not None:
            meter.measure(chunk)
        with self._lock:
            return self.frontend.process(chunk, resampled, corrected, self._grid)
