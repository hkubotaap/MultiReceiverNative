# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""2台受信 (--diversity-config): two SDRs on the same band, the better frame per slot.

A second SDR (its own profile: driver, serial, gain, calibration) runs a full
receiver chain in the same process (a quiet second std_t98 top block: its own
gain control and frequency correction, nothing published to the GUI). Each
receiver's frames carry a time on its own sample clock (channel input samples at
the 6.25 kHz bin rate); DiversitySelector puts the second receiver's times on the
first's clock and pairs the two receivers' frames slot by slot. A slot both read
goes out once as a FRAME_FLAG_DUAL packet holding both receivers' candidates
(first receiver's first, so ties keep it) and the protocol service keeps the one
that decodes best (core/protocol/dual_select.py). A slot only one receiver read
goes out as that receiver's frame once the other has passed it; ``missed`` is
counted again on the common clock, so a voice gap is filled only when neither
receiver read the slot.

With antennas a half wavelength apart (0.43 m at 351 MHz) a mobile station's
fades on the two are nearly independent, which is where this gains most.

Clock mapping. The two sample clocks start at different moments and run at
slightly different rates (each SDR's crystal; tens of ppm), and a USB overflow
on one of them drops samples, i.e. moves its clock for good. The offset is
learnt from frames both receivers read nearly alike (MATCH_SHARE of the hard
symbols: two frames of one transmission; noise agrees on ~25 %), as a median
over the recent pairs, or a line through them (rate difference) once they span
RATE_FIT_SECONDS. Pairs off the mapping by more than JUMP_FRAMES that agree with
each other start a new mapping (a dropped-sample jump). Until the first pair,
only the first receiver's frames go out.
"""
import threading
import time
from collections import deque

import numpy as np

from core.protocol.frame_layout import decode_soft_symbols, quantize_float_symbols
from core.rf.dual_demod import BAUD, FRAME_SYMBOLS, PAIR_TOLERANCE, DualFrameSelector, _frame_start, _Slot
from ipc.message_schema import FRAME_FLAG_LOOKBACK, FramePacket

PRIMARY, SECONDARY = 0, 1
MATCH_SHARE = 0.9            # equal hard symbols of two receivers' copies of one frame
RECENT_FRAMES = 40           # per receiver and channel, kept for pairing (~3 s of a call)
PAIR_WINDOW_SECONDS = 3.0    # wall-clock age of a frame still compared for pairing
PAIRS_KEPT = 400
MAPPING_SECONDS = 1200.0     # pairs older than this (first receiver's clock) are not used
RATE_FIT_SECONDS = 120.0     # pairs spanning this long also fit the rate difference
JUMP_FRAMES = 0.25           # a pair this far (frames) off the mapping is a candidate jump
JUMP_PAIRS = 3               # ...and this many agreeing ones replace the mapping
JUMP_AGREE_FRAMES = 0.05
# Never wait longer than this (wall clock) for the other receiver to pass a slot
# (it may have stalled or still be starting).
MAX_HOLD_SECONDS = 0.6
REPORT_SECONDS = 60.0


class ClockMap:
    """Second receiver's sample time -> first receiver's, from paired frames."""

    def __init__(self, frame_samples, rate):
        self.frame_samples = float(frame_samples)
        self.rate = float(rate)                 # samples per second (per channel)
        self.pairs = deque(maxlen=PAIRS_KEPT)   # (secondary time, primary - secondary)
        self.jumps = []
        self._fit = None                        # (slope, intercept) or (0, median)
        self.resets = 0

    @property
    def ready(self):
        return self._fit is not None

    def to_primary(self, t):
        if self._fit is None:
            return None
        slope, intercept = self._fit
        return float(t + slope * t + intercept)

    def add(self, secondary_t, primary_t):
        offset = float(primary_t - secondary_t)
        if self._fit is not None:
            predicted = self.to_primary(secondary_t) - secondary_t
            if abs(offset - predicted) > JUMP_FRAMES * self.frame_samples:
                self.jumps = [(t, o) for t, o in self.jumps
                              if abs(o - offset) <= JUMP_AGREE_FRAMES * self.frame_samples]
                self.jumps.append((float(secondary_t), offset))
                if len(self.jumps) >= JUMP_PAIRS:
                    self.pairs.clear()
                    self.pairs.extend(self.jumps)
                    self.jumps = []
                    self.resets += 1
                    self._refit()
                return
        self.jumps = []
        self.pairs.append((float(secondary_t), offset))
        self._refit()

    def _refit(self):
        if not self.pairs:
            self._fit = None
            return
        latest = self.pairs[-1][0]
        recent = np.array([p for p in self.pairs if latest - p[0] <= MAPPING_SECONDS * self.rate])
        t, offset = recent[:, 0], recent[:, 1]
        if t.max() - t.min() >= RATE_FIT_SECONDS * self.rate and len(t) >= 10:
            slope, intercept = np.polyfit(t - latest, offset, 1)
            # slope per sample; intercept at ``latest``
            self._fit = (float(slope), float(intercept - slope * latest))
        else:
            self._fit = (0.0, float(np.median(offset)))

    def spread(self):
        """Pairs' scatter about the mapping (samples), for the log."""
        if self._fit is None or not self.pairs:
            return None
        residual = [o - (self.to_primary(t) - t) for t, o in self.pairs]
        return float(np.median(np.abs(residual)))


class _Pending(_Slot):
    __slots__ = ("created",)

    def __init__(self, time_):
        super().__init__(time_)
        self.created = time.monotonic()


class DiversitySelector(DualFrameSelector):
    """Both receivers' frames in, one frame stream out (the frame socket)."""

    def __init__(self, transport, channels, input_rate, log=print):
        super().__init__(transport, channels, input_rate)
        self.lock = threading.RLock()
        self.clock = ClockMap(self.frame_samples, self.input_rate)
        self.floors = [None, None]         # per receiver: callable(channel) -> own time
        self.recent = [[deque(maxlen=RECENT_FRAMES) for _ in range(channels)] for _ in range(2)]
        self.unpaired = 0       # second receiver's frames before the clocks were mapped
        self.log = log
        self._report_at = time.monotonic() + REPORT_SECONDS

    # -- input --------------------------------------------------------------
    def offer_at(self, receiver, payload, at):
        """A receiver's frame; ``at``: its slot time on that receiver's clock (None: unknown)."""
        packet = FramePacket.decode(payload)
        with self.lock:
            if packet.flags & FRAME_FLAG_LOOKBACK:
                # Both receivers search the call's start; the first sync burst found goes on.
                return self.offer(receiver, None, payload)
            channel = packet.channel_id - 1
            if at is None:
                return self._send(packet) if receiver == PRIMARY else True
            self._learn(receiver, channel, packet, float(at))
            if receiver == SECONDARY:
                at = self.clock.to_primary(at)
                if at is None:
                    self.unpaired += 1
                    return True        # not on the common clock yet: only teaches the mapping
            if self.too_late(channel, packet, at):
                return True
            slots = self.pending[channel]
            match = None
            for slot in slots:
                if abs(slot.time - at) <= PAIR_TOLERANCE * self.frame_samples and slot.frames[receiver] is None:
                    match = slot
                    break
            if match is None:
                match = _Pending(at)
                slots.append(match)
                slots.sort(key=lambda s: s.time)
            match.frames[receiver] = packet
            return True

    def _learn(self, receiver, channel, packet, at):
        """Pair this frame with the other receiver's recent frames of the channel that match it."""
        symbols = np.asarray(packet.symbols)[:FRAME_SYMBOLS]
        hard = quantize_float_symbols(decode_soft_symbols(symbols))
        if not np.any(symbols):
            return
        now = time.monotonic()
        other = self.recent[1 - receiver][channel]
        best = None
        for seen, t, other_hard in other:
            if now - seen > PAIR_WINDOW_SECONDS:
                continue
            share = float(np.mean(other_hard == hard))
            if share >= MATCH_SHARE and (best is None or share > best[0]):
                best = (share, t)
        if best is not None:
            primary_t, secondary_t = (at, best[1]) if receiver == PRIMARY else (best[1], at)
            self.clock.add(secondary_t, primary_t)
        self.recent[receiver][channel].append((now, at, hard))

    # -- output -------------------------------------------------------------
    def _floor(self, receiver, channel):
        floor = self.floors[receiver]
        if floor is None:
            return None
        value = floor(channel)
        if receiver == SECONDARY:
            value = self.clock.to_primary(value)
        return value

    def _ready(self, channel, slot):
        if None not in slot.frames:
            return True
        missing = slot.frames.index(None)
        if missing == SECONDARY and not self.clock.ready:
            return True                    # no common clock yet: the first receiver alone
        if time.monotonic() - slot.created >= MAX_HOLD_SECONDS:
            return True
        floor = self._floor(missing, channel)
        return floor is not None and floor >= slot.time + PAIR_TOLERANCE * self.frame_samples

    def flush(self, final=False):
        with self.lock:
            for channel, slots in enumerate(self.pending):
                while slots and (final or self._ready(channel, slots[0])):
                    self._emit(channel, slots.pop(0))
            self._maybe_report()

    def stats(self):
        """Slots sent from both receivers / the first / the second (DualFrameSelector's
        dual / standard / weak counters), and the clock mapping."""
        return {"both": self.sent["dual"], "first": self.sent["standard"], "second": self.sent["weak"],
                "unpaired": self.unpaired, "mapped": self.clock.ready, "pairs": len(self.clock.pairs),
                "resets": self.clock.resets}

    def _maybe_report(self):
        now = time.monotonic()
        if now < self._report_at:
            return
        self._report_at = now + REPORT_SECONDS
        fit = self.clock._fit
        mapping = ("not yet (waiting for a call both receivers read)" if fit is None else
                   f"offset {fit[1] / self.input_rate:+.3f} s, rate {fit[0] * 1e6:+.1f} ppm, "
                   f"scatter {(self.clock.spread() or 0) / self.input_rate * 1e3:.1f} ms, "
                   f"{len(self.clock.pairs)} pairs, {self.clock.resets} jumps")
        stats = self.stats()
        self.log(f"2台受信: slots both {stats['both']} / first only {stats['first']} / "
                 f"second only {stats['second']}; clock {mapping}", flush=True)

    def reset(self):
        with self.lock:
            super().reset()
            for receiver in self.recent:
                for frames in receiver:
                    frames.clear()


class TimedPort:
    """A receiver's frame outlet into the selector: send(payload) / send_at(payload, time)."""

    def __init__(self, selector, receiver, clock=None, correlator=None):
        self.selector, self.receiver = selector, receiver
        self.clock, self.correlator = clock, correlator

    def send_at(self, payload, at):
        return self.selector.offer_at(self.receiver, payload, at)

    def send(self, payload):
        """Straight from a correlator (one demodulation chain): its time from the batch clock."""
        at = None
        if self.clock is not None and self.correlator is not None:
            packet = FramePacket.decode(payload)
            channel = packet.channel_id - 1
            if not packet.flags & FRAME_FLAG_LOOKBACK:
                start = _frame_start(self.correlator, channel, packet)
                if start is not None:
                    at = self.clock.time(channel, start)
        return self.selector.offer_at(self.receiver, payload, at)

    def close(self):
        if self.receiver == PRIMARY:
            self.selector.close()


class BatchClock:
    """Symbol index -> input sample time for a one-chain receiver (ChannelBankSink.observer)."""

    def __init__(self, channels, input_rate, after=None):
        self.input_rate = float(input_rate)
        self.bases = [(0, 0.0)] * channels
        self.scanned = [0.0] * channels
        self.after = after

    def begin_batch(self, correlator, anchors):
        """``anchors``: core.rf.channel_bank.symbol_anchors of this batch."""
        self.bases = [anchor if anchor is not None else base for anchor, base in zip(anchors, self.bases)]

    def end_batch(self, correlator, now):
        self.scanned = [self.time(channel, seen) for channel, seen in enumerate(correlator.symbols_seen)]
        if self.after is not None:
            self.after()

    def time(self, channel, symbol_index):
        seen, at = self.bases[channel]
        return at + (symbol_index - seen) * self.input_rate / BAUD

    def floor(self, channel):
        """No later frame of this channel starts before this: a frame goes out once all its
        symbols are scanned (a flywheel slot once FLYWHEEL_SLACK more are)."""
        return self.scanned[channel] - (FRAME_SYMBOLS + 4) * self.input_rate / BAUD


class _AfterBatch:
    def __init__(self, callback):
        self.after_batch = callback


def attach(selector, receiver, tb):
    """Route receiver ``receiver``'s frames (a std_t98 top block on the C channel bank) into ``selector``."""
    bank = tb.channel_bank
    if bank is None:
        raise ValueError("2台受信 needs the C channel bank (--c-chanbank)")
    if hasattr(bank, "selector"):          # 両方式で復調: its slot selector already has slot times
        inner = bank.selector
        inner.transport = TimedPort(selector, receiver)
        selector.floors[receiver] = inner.emit_floor
        bank.observer = _AfterBatch(selector.flush)
    else:
        clock = BatchClock(bank.dsp.channels, selector.input_rate, after=selector.flush)
        tb.sync_word_corr.transport = TimedPort(selector, receiver, clock, tb.sync_word_corr)
        selector.floors[receiver] = clock.floor
        bank.observer = clock


def secondary_config(path, primary, band=None):
    """The second receiver's config: its own profile's radio settings (driver, serial,
    gain, calibration, squelch) on the first receiver's band and channel geometry."""
    from dataclasses import replace
    from pathlib import Path

    from core.rf.backend_config import apply_band, load_config_file
    candidate = Path(path)
    if not candidate.exists():
        # The backend runs in app/; a profile path from the GUI is relative to the distribution.
        candidate = Path(__file__).resolve().parents[3] / path
    if not candidate.exists():
        raise FileNotFoundError(f"2台受信: profile not found: {path}")
    config = load_config_file(candidate)
    if band:
        config = apply_band(config, band)
    if config.sdr.sample_rate != primary.sdr.sample_rate:
        print(f"2台受信: second receiver samples at {config.sdr.sample_rate:,.0f} Hz "
              f"(first {primary.sdr.sample_rate:,.0f} Hz)", flush=True)
    sdr = replace(config.sdr, center_freq=primary.sdr.center_freq, freq_offset=primary.sdr.freq_offset)
    if (config.sdr.driver, config.sdr.device_args) == (primary.sdr.driver, primary.sdr.device_args):
        raise ValueError("2台受信: the second profile opens the same SDR as the first "
                         "(set device_args = 'serial=...' in one of them)")
    return replace(config, sdr=sdr, channelizer=primary.channelizer)


def start_pair(primary_tb, secondary_tb, log=print):
    """Join the two receivers' frame streams into the first one's frame socket."""
    outlet = primary_tb.channel_bank.selector if hasattr(primary_tb.channel_bank, "selector") \
        else primary_tb.sync_word_corr
    selector = DiversitySelector(outlet.transport, primary_tb.chain_count, primary_tb.samp_rate_post_pfb, log=log)
    attach(selector, PRIMARY, primary_tb)
    attach(selector, SECONDARY, secondary_tb)
    primary_tb.diversity = selector
    primary_tb.diversity_partner = secondary_tb
    return selector
