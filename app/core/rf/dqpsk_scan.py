# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Two-stage π/4-DQPSK watch over the whole channel raster (``--dqpsk-scan``).

A full DQPSK branch (translator, resampler, Python burst analysis) costs about
0.13 core even on noise, so one per channel (97) would need ~13 cores. Instead:

1. Detection, nearly free: the spectrum tap's FFT (10/s) gives every
   channel's power. A channel well above the raster's noise floor for two
   frames with no STD-T98 sync word lately is a candidate.
2. Confirmation: a few branches (default 3, ~0.4 core) are retuned live to
   candidates. A burst counts only when decoding confirms it (validated PICH
   or CRC-passing RTCM3 packet), exactly like the fixed targets. A branch
   stays while confirmed bursts continue; a channel that fails repeatedly
   (another mode, a spur) is left alone for a while.

The first burst of a transmission may be missed (it is detected ~0.2 s late);
periodic streams such as RTCM are caught from the next burst on.
"""
import shutil
import threading
import time
import queue
from fractions import Fraction

import numpy as np
from core.pipeline.stall_probe import timed

from core.rf.channel_energy import channel_powers, loud_channels  # noqa: F401  (channel_powers re-exported)

CANDIDATE_FRAMES = 2             # consecutive spectrum frames (0.1 s each)
SYNC_RECENT_SEC = 1.0            # an STD-T98 sync this recent: a 4FSK call, not data
MIN_DWELL_SEC = 3.0              # a burst must end and decode before giving up
IDLE_RELEASE_SEC = 3.0           # unconfirmed, no energy for this long: release
MAX_UNCONFIRMED_SEC = 15.0       # a steady non-DQPSK signal does not hold a branch
# Keep following a confirmed stream through gaps. Longer than the burst
# receiver's 10 s acquisition: a live station was confirmed ~10 s apart at times.
CONFIRMED_HOLD_SEC = 12.0
RETRY_SEC = 30.0                 # after a failed visit, the channel waits this long
STRIKES = 3                      # failed visits in a row before a channel is left alone...
BLOCK_SEC = 600.0                # ...for this long
SETTLE_SEC = 0.1                 # IQ right after a retune is dropped
BAND_SETTLE_SEC = 0.5            # spectrum frames after a band switch still show the old band
DEFAULT_BRANCHES = 3


class ScanScheduler:
    """Which channel each confirmation branch watches. Pure logic, times in seconds.

    ``update`` takes one spectrum frame's channel powers and returns
    ``[("assign", branch, channel), ("release", branch, channel)]``.
    ``confirmed(branch, now)`` reports a confirmed burst on a branch.
    """

    def __init__(self, branch_count, channel_count, excluded=()):
        self.branches = [None] * branch_count    # channel or None
        self._state = [None] * branch_count      # dict per assigned branch
        self.reset(channel_count, excluded)

    def reset(self, channel_count, excluded=()):
        """A new raster: forget everything; returns the releases to apply."""
        releases = [("release", index, channel) for index, channel in enumerate(self.branches) if channel is not None]
        self.channel_count = channel_count
        self.excluded = frozenset(excluded)
        self.branches = [None] * len(self.branches)
        self._state = [None] * len(self.branches)
        self._above = np.zeros(channel_count, dtype=int)
        self._strikes = {}
        self._blocked_until = {}
        return releases

    def confirmed(self, branch, now):
        state = self._state[branch]
        if state is not None:
            state["confirmed_at"] = now

    def blocked(self, channel, now):
        return self._blocked_until.get(channel, -np.inf) > now

    def update(self, powers_db, sync_recent, now):
        powers = np.asarray(powers_db, dtype=np.float64)[:self.channel_count]
        loud, _floor = loud_channels(powers)
        self._above = np.where(loud, self._above + 1, 0)
        actions = []
        for index, channel in enumerate(self.branches):
            if channel is None:
                continue
            state = self._state[index]
            if loud[channel]:
                state["energy_at"] = now
            confirmed = state["confirmed_at"] is not None
            if channel in sync_recent:
                done = True                           # an STD-T98 call took the channel
            elif confirmed:
                done = now - state["confirmed_at"] > CONFIRMED_HOLD_SEC
            else:
                done = (now - state["assigned_at"] >= MIN_DWELL_SEC and now - state["energy_at"] > IDLE_RELEASE_SEC
                        or now - state["assigned_at"] > MAX_UNCONFIRMED_SEC)
            if done:
                actions.append(self._release(index, now))
        watched = set(self.branches)
        candidates = [channel for channel in np.argsort(-powers)
                      if self._above[channel] >= CANDIDATE_FRAMES and channel not in watched
                      and channel not in sync_recent and channel not in self.excluded
                      and not self.blocked(channel, now)]
        for index in range(len(self.branches)):
            if self.branches[index] is None and candidates:
                channel = int(candidates.pop(0))
                self.branches[index] = channel
                self._state[index] = {"assigned_at": now, "energy_at": now, "confirmed_at": None}
                actions.append(("assign", index, channel))
        return actions

    def _release(self, index, now):
        channel, state = self.branches[index], self._state[index]
        if state["confirmed_at"] is None:
            strikes = self._strikes.get(channel, 0) + 1
            self._blocked_until[channel] = now + RETRY_SEC
            if strikes >= STRIKES:
                self._blocked_until[channel] = now + BLOCK_SEC
                strikes = 0
            self._strikes[channel] = strikes
        else:
            self._strikes.pop(channel, None)
        self.branches[index] = None
        self._state[index] = None
        return ("release", index, channel)


def attach_scan(tb, args, fixed_frequencies, directory, publisher_factory):
    """Build the confirmation branches and hook the detector to the spectrum tap."""
    from core.rf.gr_compat import filter, gr
    from core.analysis.dqpsk_rtcm import FS, BurstReceiver, SessionRecorder

    rate = tb.samp_rate_post_resamp1
    decimation = max(1, int(rate // 96000))
    taps = filter.firdes.low_pass(1, rate, 9000, 3000)
    ratio = Fraction(FS * decimation / rate).limit_denominator(100000)
    save_iq = not args.dqpsk_no_iq and not args.dqpsk_no_save
    save_data = not args.dqpsk_no_save

    class Branch(gr.sync_block):
        """One retunable confirmation branch; analysis runs on its own thread."""

        def __init__(self, index, controller):
            gr.sync_block.__init__(self, name='dqpsk_scan', in_sig=[np.complex64], out_sig=[])
            self.index, self.controller = index, controller
            self.queue = queue.Queue(maxsize=24)
            self.stopping = threading.Event()
            self.generation = 0          # bumped on every assign / release
            self.assigned = False
            self.discard = 0
            self.offset = 0
            self.translator = filter.freq_xlating_fir_filter_ccc(decimation, taps, 0.0, rate)
            self.resampler = filter.rational_resampler_ccc(interpolation=ratio.numerator,
                                                           decimation=ratio.denominator)
            for stage in (self.translator, self.resampler):
                if hasattr(stage, 'active'):    # the native filters do nothing while this branch is idle
                    stage.active = lambda: self.assigned
            self.publisher = publisher_factory()
            self.thread = threading.Thread(target=self.run, name=f'DQPSK scan {index}', daemon=True)
            self.thread.start()

        def assign(self, frequency, center):
            self.translator.set_center_freq(frequency - center)
            self.generation += 1
            self.discard = int(SETTLE_SEC * FS)
            self.assigned = True
            self._post(('assign', self.generation, frequency, center))

        def release(self):
            self.assigned = False
            self.generation += 1
            self._post(('release', self.generation))

        def _post(self, item):
            # Control items must not be lost to a full queue.
            while not self.stopping.is_set():
                try:
                    self.queue.put(item, timeout=.5)
                    return
                except queue.Full:
                    continue

        @timed("dqpsk_scan")
        def work(self, inputs, outputs):
            z = inputs[0]
            if self.assigned and not self.stopping.is_set():
                kept = z[self.discard:]
                self.discard = max(0, self.discard - len(z))
                if len(kept):
                    try:
                        self.queue.put_nowait(('iq', self.generation, self.offset, kept.copy()))
                    except queue.Full:
                        pass   # recorded as a gap by the analysis thread
                self.offset += len(kept)
            return len(z)

        def run(self):
            session = None   # (generation, record, receiver, base count, expected offset)
            last_publish = 0.0
            try:
                while not self.stopping.is_set() or not self.queue.empty():
                    try:
                        item = self.queue.get(timeout=.1)
                    except queue.Empty:
                        continue
                    if item[0] in ('assign', 'release'):
                        if session is not None:
                            self._finish(session)
                            session = None
                        if item[0] == 'assign':
                            _, generation, frequency, center = item
                            record = SessionRecorder(directory, frequency, save_iq=save_iq, save_data=save_data,
                                                     metadata=dict(center_hz=center, input_sample_rate_hz=rate,
                                                                   source='scan', scan_branch=self.index))
                            state = {'generation': generation, 'record': record, 'expected': None,
                                     'base': self.controller.confirmed_total(frequency), 'seen': 0}

                            def consume(result, state=state):
                                state['record'].consume(result)
                                if state['record'].confirmed_bursts != state['seen']:
                                    state['seen'] = state['record'].confirmed_bursts
                                    self.controller.confirmed(self.index, time.monotonic())
                                    self._publish(state)

                            def activity(active, state=state):
                                state['record'].active = active
                                self._publish(state)

                            state['receiver'] = BurstReceiver(consume, activity)
                            session = state
                            self._publish(session)
                        continue
                    _, generation, offset, z = item
                    if session is None or generation != session['generation']:
                        continue
                    expected = session['expected']
                    gap = 0 if expected is None else offset - expected
                    session['expected'] = offset + len(z)
                    if gap:
                        session['receiver'].reset()
                    session['record'].feed_iq(z, gap)
                    session['receiver'].feed(z)
                    if time.monotonic() - last_publish >= 1:
                        session['record']._write_metadata()
                        self._publish(session)
                        last_publish = time.monotonic()
                if session is not None:
                    self._finish(session)
            except Exception as exc:
                self.stopping.set()
                print(f'DQPSK scan branch {self.index} failed: {exc}', flush=True)
            finally:
                self.publisher.close()

        def _snapshot(self, session):
            snapshot = session['record'].snapshot()
            snapshot['confirmed_bursts'] += session['base']
            snapshot['scan'] = True
            return snapshot

        def _publish(self, session):
            self.publisher.publish(payload_dict={'dqpsk': self._snapshot(session)})

        def _finish(self, session):
            record = session['record']
            session['receiver'].close()
            record.active = False
            self.controller.add_confirmed(record.frequency_hz, record.confirmed_bursts)
            self._publish(session)
            record.close()
            if not record.confirmed_bursts and record.path is not None:
                # A visit that confirmed nothing (noise, another mode) leaves no files.
                shutil.rmtree(record.path, ignore_errors=True)

        def close(self):
            self.stopping.set()
            self.thread.join(timeout=15)

    class Controller:
        """Detector on the spectrum tap's thread; retunes branches; follows band switches."""

        def __init__(self):
            self.lock = threading.Lock()
            self.totals = {}   # frequency -> confirmed bursts of finished visits
            self.branches = [Branch(index, self) for index in range(args.dqpsk_scan_branches)]
            self.scheduler = ScanScheduler(len(self.branches), 0)
            self.retune(tb.rf_freq + tb.freq_offset, tb.num_channels)

        def retune(self, center, channel_count):
            with self.lock:
                self.ignore_until = time.monotonic() + BAND_SETTLE_SEC
                self.center, self.channel_count = float(center), int(channel_count)
                self.offsets = [(index - channel_count // 2) * tb.config.channelizer.channel_spacing
                                for index in range(channel_count)]
                excluded = {index for index, offset in enumerate(self.offsets)
                            if any(abs(center + offset - frequency) < 1000 for frequency in fixed_frequencies)}
                for _, index, _ in self.scheduler.reset(channel_count, excluded):
                    self.branches[index].release()

        def confirmed_total(self, frequency):
            with self.lock:
                return self.totals.get(frequency, 0)

        def add_confirmed(self, frequency, count):
            with self.lock:
                self.totals[frequency] = self.totals.get(frequency, 0) + count

        def confirmed(self, branch, now):
            with self.lock:
                self.scheduler.confirmed(branch, now)

        def on_spectrum(self, db, sample_rate, now):
            correlator = tb.sync_word_corr
            with self.lock:
                if now < self.ignore_until:
                    return
                powers = channel_powers(db, sample_rate, self.offsets)
                sync_recent = {channel for channel in range(self.channel_count)
                               if now - correlator.last_detect_at[channel] <= SYNC_RECENT_SEC}
                for action, index, channel in self.scheduler.update(powers, sync_recent, now):
                    if action == 'assign':
                        self.branches[index].assign(self.center + self.offsets[channel], self.center)
                    else:
                        self.branches[index].release()

    controller = Controller()
    for branch in controller.branches:
        tb.connect(tb._correct_iq, branch.translator, branch.resampler, branch)
    tb.spectrum_tap.listeners.append(controller.on_spectrum)
    tb.dqpsk_scanner = controller
    print(f'DQPSK scan enabled: {len(controller.branches)} confirmation branches over {tb.num_channels} channels',
          flush=True)
    return [(branch.translator, branch.resampler, branch) for branch in controller.branches]
