# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""両方式で復調 (--dual-demod): standard and weak-station demodulation side by side.

The weak-station chain (a narrower pre-discriminator low-pass, stricter sync match)
reads more frames of weak stations but tolerates less carrier offset. Its first form
(1600 Hz + RRC matched filter) also blurred the symbols of every other station: on 24
captures its AMBE C0 errors were 2.5-4x the standard chain's on strong/mid stations and
ALINCO RALCWI frames failed outright (diagnostics/weak_demod_ambe_ber_20261030); both
chains now share the standard matched filter, which removed that error floor. Here both
chains run in the C channel bank, each with its own sync-word correlator, and a
selector pairs their frames slot by slot on a common clock (channel input
samples). A slot both chains read goes out once as a FRAME_FLAG_DUAL packet
holding both candidates; the protocol service decodes the two and keeps the
better one (core/protocol/dual_select.py), which keeps the decoding out of the
RF process. A slot only one chain read goes out as that chain's frame once the other chain
has scanned past it, so the selection adds almost no delay.

The selector re-counts ``missed`` on the common clock, so a voice gap is filled
only when neither chain read the slot.
"""
import os
import time
from dataclasses import replace

import numpy as np
from core.rf.gr_compat import gr

from core.pipeline.stall_probe import timed
from core.rf.channel_bank import BAUD, IQ_LOOKBACK_SECONDS, LOOKBACK_ENV, LOOKBACK_SECONDS, symbol_anchors
from collections import deque

from core.protocol.frame_layout import decode_soft_symbols, quantize_float_symbols
from ipc.message_schema import (FRAME_FLAG_BACKFILL, FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_INVERTED, FRAME_FLAG_LOOKBACK,
                                FRAME_FLAG_SYNC_DETECTED, FramePacket)

STANDARD, WEAK = 0, 1
FRAME_SYMBOLS = 192
MAX_MISSED = 12              # the correlator's MAX_TRACKED_MISSED_FRAMES
PAIR_TOLERANCE = 0.4         # frames: two chains' slots this close are the same slot
# A slot one chain read goes out once the other chain's symbols have passed its
# end by this much (frames) without a frame there: no fixed hold, so the voice
# keeps the timing it has without --dual-demod. The channel bank releases symbols
# in uneven chunks, which a hold on the input clock turned into 0.2-0.6 s jitter.
PASSED_MARGIN = 0.5
# Never wait longer than this (s of input) on the other chain, e.g. while it drops
# its input after a band switch.
MAX_HOLD_SECONDS = 0.5
LOOKBACK_DEDUP_NS = 1_000_000_000
# 通話の頭の同期バースト探し costs 0.1-0.2 s per search; both chains searching the
# same call start stalled the RF thread for up to 0.3 s and cut live audio. The weak
# chain searches only calls the standard chain has not detected within this long.
STANDARD_CALL_SECONDS = 1.0


def _frame_start(correlator, channel, packet):
    """Start (symbol index) of the frame a correlator is sending: what it says it sends
    (send_start: also a さかのぼり回収 frame), else its flywheel or detected slot."""
    sending = getattr(correlator, "send_start", None)
    if sending is not None and sending[channel] is not None:
        return sending[channel]
    return correlator.fly_next[channel] if packet.flags & FRAME_FLAG_FLYWHEEL else correlator.last_frame_start[channel]


class _NullPublisher:
    def publish(self, *args, **kwargs):
        pass

    def close(self):
        pass


class _Port:
    """Transport stand-in for one chain's correlator: hands each frame to the selector."""

    def __init__(self, selector, chain, correlator):
        self.selector, self.chain, self.correlator = selector, chain, correlator

    def send(self, payload):
        return self.selector.offer(self.chain, self.correlator, payload)

    def close(self):
        if self.chain == STANDARD:
            self.selector.close()


class _Slot:
    __slots__ = ("time", "frames")

    def __init__(self, time_):
        self.time = time_
        self.frames = [None, None]   # per chain: FramePacket


class DualFrameSelector:
    """Pairs the two correlators' frames per channel and sends one packet per slot."""

    def __init__(self, transport, channels, input_rate):
        self.transport = transport
        self.input_rate = float(input_rate)
        self.frame_samples = FRAME_SYMBOLS * self.input_rate / BAUD
        self.max_hold = MAX_HOLD_SECONDS * self.input_rate + self.frame_samples
        self.sequence = 0
        self.now = 0.0                               # input samples processed per channel
        self.pending = [[] for _ in range(channels)]  # _Slot, oldest first
        self.last_detected = [None] * channels        # time of the last sent detected slot
        self.last_emitted = [None] * channels         # time of the last sent slot of any kind
        self.late_backfill = 0                        # さかのぼり回収 frames for slots already sent
        # Per channel, the candidates of recently sent slots (hard, float), and the last frame time.
        self.recent_sent = [deque(maxlen=40) for _ in range(channels)]
        self.last_ns = [0] * channels
        self.last_lookback_ns = [None] * channels
        # Per chain and channel: (correlator symbol index, input sample) at this batch's start.
        self.bases = [[(0, 0.0)] * channels, [(0, 0.0)] * channels]
        # Per chain and channel: the time its correlator has scanned up to.
        self.progress = [[0.0] * channels, [0.0] * channels]
        self.sent = {"dual": 0, "standard": 0, "weak": 0}

    @timed("rf.select")
    def begin_batch(self, chain, correlator, now, anchors=None):
        """``anchors``: per channel (symbol index, input sample time) from symbol_anchors, or
        None for a channel without symbols (its previous one is kept). Without them each
        channel's count is placed at ``now`` (tests)."""
        if anchors is None:
            self.bases[chain] = [(seen, now) for seen in correlator.symbols_seen]
            return
        self.bases[chain] = [anchor if anchor is not None else base
                             for anchor, base in zip(anchors, self.bases[chain])]

    @timed("rf.select")
    def end_batch(self, chain, correlator):
        self.progress[chain] = [self._time(chain, channel, seen) for channel, seen in enumerate(correlator.symbols_seen)]

    def _time(self, chain, channel, symbol_index):
        seen, at = self.bases[chain][channel]
        return at + (symbol_index - seen) * self.input_rate / BAUD

    def offer(self, chain, correlator, payload):
        packet = FramePacket.decode(payload)
        channel = packet.channel_id - 1
        if packet.flags & FRAME_FLAG_LOOKBACK:
            # Both chains search the call's start; the first sync burst found goes on.
            last = self.last_lookback_ns[channel]
            if last is not None and abs(packet.monotonic_ns - last) < LOOKBACK_DEDUP_NS:
                return True
            self.last_lookback_ns[channel] = packet.monotonic_ns
            return self._send(packet)
        start = _frame_start(correlator, channel, packet)
        if start is None:
            return self._send(packet)
        at = self._time(chain, channel, start)
        if self.too_late(channel, packet, at):
            return True
        slots = self.pending[channel]
        match = None
        for slot in slots:
            if abs(slot.time - at) <= PAIR_TOLERANCE * self.frame_samples and slot.frames[chain] is None:
                match = slot
                break
        if match is None:
            match = _Slot(at)
            slots.append(match)
            slots.sort(key=lambda s: s.time)
        match.frames[chain] = packet
        return True

    def too_late(self, channel, packet, at):
        """A さかのぼり回収 frame for a slot at or before one already sent as a detected
        frame: the other chain (or receiver) delivered that slot. A slot that went out only
        as a flywheel probe (on the old slot grid, often unreadable) stays open to it."""
        if not packet.flags & FRAME_FLAG_BACKFILL:
            return False
        last = self.last_detected[channel]
        late = last is not None and at <= last + PAIR_TOLERANCE * self.frame_samples
        if not late:
            # The other chain's (or receiver's) flywheel probe of this slot may have decoded.
            from core.rf.sync_word_correlator import delivered, traffic_identity
            polarity = -1 if packet.flags & FRAME_FLAG_INVERTED else 1
            frame = decode_soft_symbols(packet.symbols[:FRAME_SYMBOLS])
            identity = traffic_identity(frame * polarity)
            late = identity is not None and delivered(self.recent_sent[channel], frame, identity, polarity)
        if late:
            self.late_backfill += 1
        return late

    def _ready(self, channel, slot):
        if None not in slot.frames:
            return True
        other = slot.frames.index(None)
        end = slot.time + self.frame_samples
        return (self.progress[other][channel] >= end + PASSED_MARGIN * self.frame_samples
                or self.now - slot.time >= self.max_hold)

    @timed("rf.select")
    def flush(self, final=False):
        for channel, slots in enumerate(self.pending):
            while slots and (final or self._ready(channel, slots[0])):
                self._emit(channel, slots.pop(0))

    def _emit(self, channel, slot):
        self.last_emitted[channel] = slot.time
        standard, weak = slot.frames
        both = [p for p in slot.frames if p is not None]
        detected = any(not p.flags & FRAME_FLAG_FLYWHEEL for p in both)
        previous = self.last_detected[channel]
        gap = None if previous is None else int(round((slot.time - previous) / self.frame_samples))
        # A chain's own count also knows its detections the ghost filter dropped
        # (never sent here), so the smallest count is the right one.
        own = [p.missed for p in both if bool(p.flags & FRAME_FLAG_FLYWHEEL) != detected]
        if detected:
            missed = min([gap - 1 if gap is not None and 0 < gap - 1 <= MAX_MISSED else 0] + own)
            self.last_detected[channel] = slot.time
        else:
            if gap is None or not 1 <= gap <= MAX_MISSED:
                return
            missed = min([gap] + own)  # flywheel: slots after the last detected frame
        kind = FRAME_FLAG_SYNC_DETECTED if detected else FRAME_FLAG_FLYWHEEL
        first = next(p for p in both if bool(p.flags & FRAME_FLAG_FLYWHEEL) != detected)
        flags = (first.flags & ~(FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_FLYWHEEL)) | kind
        if (standard is not None and weak is not None
                and (standard.flags & FRAME_FLAG_INVERTED) == (weak.flags & FRAME_FLAG_INVERTED)):
            symbols = np.concatenate((standard.symbols, weak.symbols))
            flags |= FRAME_FLAG_DUAL
            self.sent["dual"] += 1
        else:
            symbols = first.symbols
            self.sent["standard" if first is standard else "weak"] += 1
        for at in range(0, len(symbols) - FRAME_SYMBOLS + 1, FRAME_SYMBOLS):
            frame = decode_soft_symbols(symbols[at:at + FRAME_SYMBOLS])
            self.recent_sent[channel].append((quantize_float_symbols(frame), frame))
        # Frame times never step back on a channel (the protocol service reads that as a new call).
        ns = max(int(first.monotonic_ns), self.last_ns[channel] + 1)
        self.last_ns[channel] = ns
        self._send(FramePacket(sequence=0, monotonic_ns=ns, channel_id=channel + 1,
                               flags=flags, symbols=symbols, missed=missed), slot.time)

    def _send(self, packet, at=None):
        """``at``: the slot's time (input samples); a 2台受信 port takes it with the frame."""
        packet = replace(packet, sequence=self.sequence)
        self.sequence += 1
        send_at = getattr(self.transport, "send_at", None)
        if at is not None and send_at is not None:
            return send_at(packet.encode(), at)
        return self.transport.send(packet.encode())

    def emit_floor(self, channel):
        """Input-sample time below which no further slot of ``channel`` will be sent
        (2台受信 waits on this): the oldest pending slot, else what both chains have
        scanned less the frame and margin a slot waits for."""
        pending = self.pending[channel]
        scanned = min(self.progress[0][channel], self.progress[1][channel])
        floor = scanned - (1 + PASSED_MARGIN) * self.frame_samples
        return min(pending[0].time, floor) if pending else floor

    def reset(self):
        """Band switch: frames of the old band are dropped with the correlators' state."""
        for slots in self.pending:
            slots.clear()
        self.last_detected = [None] * len(self.pending)
        self.last_emitted = [None] * len(self.pending)
        for sent in self.recent_sent:
            sent.clear()

    def close(self):
        self.transport.close()


def make_weak_correlator(channels, **kwargs):
    """A second correlator for the weak chain: no socket, status or unknown-signal report of its own."""
    from core.rf.sync_word_correlator import SyncWordCorrelator
    return SyncWordCorrelator(channel_count=channels, transport=_NullPublisher(),
                              status_publisher=_NullPublisher(), **kwargs)


def _share_lookback(standard, weak):
    """One search budget for both chains, and the weak chain searches only calls the standard chain misses."""
    if not hasattr(weak, "_maybe_lookback"):
        return
    weak._search_allowed = standard._search_allowed
    search = weak._maybe_lookback

    def maybe_lookback(channel_index, start):
        if standard.clock.monotonic() - standard.last_detect_at[channel_index] < STANDARD_CALL_SECONDS:
            return None
        return search(channel_index, start)

    weak._maybe_lookback = maybe_lookback


class DualChannelBankSink(gr.sync_block):
    """PFB outputs in; both chains' symbols into their correlators; one frame stream out."""

    def __init__(self, standard_dsp, weak_dsp, standard_correlator, weak_correlator, input_rate,
                 lookback_seconds=None):
        gr.sync_block.__init__(self, name="c_dual_channel_bank",
                               in_sig=[np.complex64] * standard_dsp.channels, out_sig=[])
        self.dsps = (standard_dsp, weak_dsp)
        self.correlators = (standard_correlator, weak_correlator)
        self.dsp = standard_dsp                      # what single-bank callers inspect
        self.selector = DualFrameSelector(standard_correlator.transport, standard_dsp.channels, input_rate)
        for chain, correlator in enumerate(self.correlators):
            correlator.transport = _Port(self.selector, chain, correlator)
        self._enabled = [True] * standard_dsp.channels
        self._samples = 0
        if lookback_seconds is None:
            lookback_seconds = 0.0 if os.environ.get(LOOKBACK_ENV, "1") == "0" else LOOKBACK_SECONDS
        from core.rf.sync_word_correlator import lookback_diagnostics_enabled
        for dsp, correlator in zip(self.dsps, self.correlators):
            if lookback_seconds > 0 and hasattr(correlator, "lookback_source"):
                dsp.set_lookback(int(round(lookback_seconds * dsp.sps * BAUD)))
                correlator.lookback_source = lambda index, dsp=dsp: (dsp.lookback(index), dsp.sps)
                if hasattr(correlator, "refine_source"):
                    from core.rf.frame_refine import make_source
                    correlator.refine_source = make_source(dsp, correlator.input_gain)
                if hasattr(correlator, "iq_source") and lookback_diagnostics_enabled():
                    iq_rate = dsp.sps * BAUD / dsp.interp
                    dsp.set_iq_lookback(int(round(IQ_LOOKBACK_SECONDS * iq_rate)))
                    correlator.iq_source = lambda index, dsp=dsp, rate=iq_rate: (dsp.iq_lookback(index), rate)
            if hasattr(correlator, "power_source"):
                correlator.power_source = dsp.powers
        _share_lookback(standard_correlator, weak_correlator)
        self.observer = None    # 2台受信 (core/rf/diversity.py): told after each batch
        from core.rf.channel_bank import make_eye_monitor
        self.eye = make_eye_monitor(standard_dsp, self.correlators)   # standard chain's eye, either chain's calls

    @timed("chanbank")
    def work(self, input_items, output_items):
        return self.process_batch(input_items, len(input_items[0]))

    def process_batch(self, input_items, n):
        """One batch of ``n`` samples per channel, through both demodulator banks (see ChannelBankSink)."""
        if not n:
            return n
        standard, weak = self.correlators
        if standard._reset_requested:      # band switch: both chains start over
            weak.request_reset()
            self.selector.reset()
        weak.ghost_plan = standard.ghost_plan
        end = self._samples + n
        for chain, (dsp, correlator) in enumerate(zip(self.dsps, self.correlators)):
            symbols = dsp.process(input_items, n)
            self.selector.begin_batch(chain, correlator, float(self._samples), symbol_anchors(
                dsp, correlator.symbols_seen, [len(s) for s in symbols], end))
            correlator.process_symbols(symbols)
            self.selector.end_batch(chain, correlator)
        self._samples = end
        self.selector.now = float(self._samples)
        self.selector.flush()
        if self.observer is not None:
            self.observer.after_batch()
        if self.eye is not None:
            self.eye.update()
        return n

    def set_eye_channels(self, channels, include_idle=False):
        if self.eye is None:
            return False
        self.eye.set_channels(channels, include_idle)
        return True

    def set_squelch_threshold(self, squelch_db):
        for dsp in self.dsps:
            dsp.set_threshold(squelch_db)

    def set_channel_enabled(self, index, enabled):
        self._enabled[index] = bool(enabled)
        for dsp in self.dsps:
            dsp.set_enabled(index, enabled)

    def channel_enabled(self, index):
        return self._enabled[index]

    def stats(self):
        return dict(self.selector.sent)
