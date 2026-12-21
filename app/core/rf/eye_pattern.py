# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""アイパターン: eye diagrams of chosen channels from the C channel bank's matched-filter ring.

The C bank (--c-chanbank) keeps each channel's matched-filter output (the symbol
sync input, ~26 samples per symbol at 62.5 kHz) for the call-head search
(core/rf/sync_lookback.py). Every ``INTERVAL_SEC`` the monitor reads the newest
``TAIL_SYMBOLS`` of each chosen channel that carries a call (a sync word in the last
``ACTIVE_SEC``), folds them over two symbols and publishes a small density image
plus figures through the RF status socket ({"eye": ...}, channel_id = channel index).

Nothing here touches the symbols the receiver decodes: it only reads the ring
between two process calls, like the call-head search does.

Timing: the sampling phase is where the mean square of the samples peaks (a
raised-cosine pulse is largest at its symbol instants). Levels: 4FSK symbols are
equally likely, so mean |s| over the symbol instants is twice the inner level u;
levels sit at about +-u and +-3u. u corresponds to the 315 Hz inner deviation
(fm_demod_gain), which turns the centre offset into Hz.
"""
import base64
import collections
import os
import time
import zlib

import numpy as np
from core.pipeline.stall_probe import timed

COLUMNS = 96            # image width: two symbols
ROWS = 64               # image height: +-RANGE_UNITS inner levels
SPAN_SYMBOLS = 2.0
RANGE_UNITS = 4.5
TAIL_SYMBOLS = 480      # 0.2 s per image
INTERVAL_SEC = 0.10
ACTIVE_SEC = 0.6        # a sync word this recently = the channel carries a call
PER_CALL = 4            # images per channel-bank work() call (~3 ms each): no long pause there
PHASES = 32
POINTS_PER_SYMBOL = 144 # trace points per symbol after interpolation (3 per column: no stripes)
INNER_DEVIATION_HZ = 315.0
GAMMA = 0.8
EDGE_PERCENT = 2.0      # eye edges: 2nd / 98th percentile of each level's samples
MIN_LEVEL_SAMPLES = 8


def sampling_phase(samples, sps, phases=PHASES):
    """Sampling offset (samples, 0..sps) where the mean square at the symbol instants peaks."""
    n = len(samples)
    count = int((n - 1 - sps) // sps)
    grid = np.arange(n, dtype=np.float64)
    best, best_power = 0.0, -1.0
    for phase in np.arange(phases) * (sps / phases):
        power = float(np.mean(np.interp(phase + np.arange(count) * sps, grid, samples) ** 2))
        if power > best_power:
            best, best_power = float(phase), power
    return best


def level_figures(symbols):
    """(centre, inner level u, eye opening 0..1, spread 0..1) of 4FSK symbol values, or None."""
    # Equally likely symbols average to the centre (a frequency offset moves all levels).
    centre = float(np.mean(symbols))
    u = float(np.mean(np.abs(symbols - centre))) / 2.0
    if not np.isfinite(u) or u <= 0:
        return None
    for _ in range(3):    # classify, centre on the level means, classify again
        shifted = symbols - centre
        index = np.digitize(shifted, (-2 * u, 0.0, 2 * u))
        means = [float(np.mean(shifted[index == k])) for k in range(4) if np.count_nonzero(index == k)]
        if len(means) < 4:
            break
        centre += float(np.mean(means))
    shifted = symbols - centre
    index = np.digitize(shifted, (-2 * u, 0.0, 2 * u))
    groups = [shifted[index == k] for k in range(4)]
    nearest = (np.clip(index, 0, 3) * 2 - 3) * u
    spread = float(np.sqrt(np.mean((shifted - nearest) ** 2)) / (2 * u))
    if any(len(group) < MIN_LEVEL_SAMPLES for group in groups):
        return centre, u, 0.0, min(1.0, spread)
    ratios = []
    for low, high in zip(groups, groups[1:]):
        top = np.percentile(low, 100 - EDGE_PERCENT)
        bottom = np.percentile(high, EDGE_PERCENT)
        spacing = float(np.mean(high) - np.mean(low))
        ratios.append((bottom - top) / spacing if spacing > 0 else 0.0)
    return centre, u, float(np.clip(min(ratios), 0.0, 1.0)), min(1.0, spread)


def eye_image_python(samples, sps):
    """The eye of a matched-filter stretch: dict of image (ROWS x COLUMNS uint8, top row
    = +RANGE_UNITS) and figures, or None when it is too short or silent."""
    x = np.asarray(samples, dtype=np.float64)
    if len(x) < 64 * sps or not np.all(np.isfinite(x)):
        return None
    phase = sampling_phase(x, sps)
    count = int((len(x) - 1 - phase) // sps)
    grid = np.arange(len(x), dtype=np.float64)
    symbols = np.interp(phase + np.arange(count) * sps, grid, x)
    figures = level_figures(symbols)
    if figures is None:
        return None
    centre, u, opening, spread = figures
    # The trace, interpolated to POINTS_PER_SYMBOL, folded over two symbols with the
    # symbol instants at 1/4 and 3/4 of the width.
    step = sps / POINTS_PER_SYMBOL
    positions = np.arange(0.0, len(x) - 1, step)
    values = (np.interp(positions, grid, x) - centre) / u
    ui = (positions - phase) / sps
    column = (np.mod(ui + 0.5, SPAN_SYMBOLS) * (COLUMNS / SPAN_SYMBOLS)).astype(np.int64)
    row = np.floor((RANGE_UNITS - values) * (ROWS / (2 * RANGE_UNITS))).astype(np.int64)
    keep = (row >= 0) & (row < ROWS) & (column >= 0) & (column < COLUMNS)
    counts = np.bincount(row[keep] * COLUMNS + column[keep], minlength=ROWS * COLUMNS).astype(np.float64)
    # Brightness: density against a high percentile of the lit cells (the crossings would
    # otherwise set the scale), with a gamma that keeps faint traces visible.
    lit = counts[counts > 0]
    scale = np.percentile(lit, 99.5) if lit.size else 0.0
    image = np.zeros(ROWS * COLUMNS, dtype=np.uint8) if scale <= 0 else \
        np.round(255.0 * np.clip(counts / scale, 0.0, 1.0) ** GAMMA).astype(np.uint8)
    return {"image": image.reshape(ROWS, COLUMNS), "opening": opening, "spread": spread,
            "offset_hz": centre / u * INNER_DEVIATION_HZ, "symbols": int(count)}


def backend():
    """C when present; retain the Python calculator for fallback/comparison."""
    if os.environ.get('STD_T98_EYE_BACKEND', '').strip().lower() == 'python':
        return 'python'
    from core.rf import eye_fast
    if (COLUMNS, ROWS, SPAN_SYMBOLS, RANGE_UNITS, PHASES, POINTS_PER_SYMBOL,
            GAMMA, INNER_DEVIATION_HZ, EDGE_PERCENT, MIN_LEVEL_SAMPLES) != eye_fast.SETTINGS:
        return 'python'  # Calibration/debug constants must never silently use a different C profile.
    return 'c' if eye_fast.available() else 'python'


def eye_image(samples, sps):
    if not np.isfinite(sps) or sps <= 0:
        raise ValueError('アイパターンのシンボル周期が不正です')
    if backend() == 'c':
        from core.rf import eye_fast
        return eye_fast.eye_image(samples, sps)
    return eye_image_python(samples, sps)


def eye_payload(eye, active):
    """The status payload of one channel's eye (JSON-safe)."""
    return {"eye": {"w": COLUMNS, "h": ROWS, "range": RANGE_UNITS,
                    "img": base64.b64encode(zlib.compress(eye["image"].tobytes(), 6)).decode("ascii"),
                    "open": round(100 * eye["opening"], 1), "spread": round(100 * eye["spread"], 1),
                    "offset_hz": round(eye["offset_hz"], 1), "symbols": eye["symbols"], "active": bool(active)}}


def decode_payload(state):
    """GUI side: (ROWS x COLUMNS uint8 image, figures dict) of an {"eye": ...} payload, or None."""
    try:
        width, height = int(state["w"]), int(state["h"])
        raw = base64.b64decode(state["img"])
        image = np.frombuffer(zlib.decompress(raw, bufsize=width * height) if raw[:1] == b"x" else raw,
                              dtype=np.uint8)
        if width <= 0 or height <= 0 or image.size != width * height:
            return None
        figures = {key: float(state[key]) for key in ("open", "spread", "offset_hz")}
        if not all(np.isfinite(value) for value in figures.values()):
            return None
        figures["active"] = bool(state.get("active", True))
        figures["range"] = float(state.get("range", RANGE_UNITS))
        return image.reshape(height, width), figures
    except (KeyError, TypeError, ValueError, zlib.error):
        return None


class EyeMonitor:
    """Chosen channels' eyes, published from the channel bank's work() between process calls."""

    def __init__(self, dsp, detect_sources, publisher, clock=time.monotonic):
        self.dsp = dsp
        self.detect_sources = tuple(detect_sources)   # lists of each channel's last sync (monotonic s)
        self.publisher = publisher
        self.clock = clock
        self.channels = ()          # replaced whole by set_channels (control thread)
        self.include_idle = False
        self._next = 0.0
        self._queue = collections.deque()
        self._active = set()

    def set_channels(self, channels, include_idle=False):
        count = self.dsp.channels
        self.channels = tuple(sorted({int(c) for c in channels if 0 <= int(c) < count}))
        self.include_idle = bool(include_idle)

    def _last_detect(self, channel):
        latest = 0.0
        for source in self.detect_sources:
            try:
                latest = max(latest, float(source[channel] or 0.0))
            except (IndexError, TypeError, ValueError):
                pass
        return latest

    @timed('eye_pattern')
    def update(self):
        """Called after each process call: start a round every INTERVAL_SEC, draw PER_CALL of it."""
        channels, include_idle = self.channels, self.include_idle
        if not channels or self.publisher is None:   # window closed: nothing to do
            self._queue.clear()
            return 0
        if self.dsp.lookback_samples <= 0:
            # No call-head search ring: make a short one now (here, between process calls,
            # where the C bank may reallocate it); it fills from the next batch on.
            self.dsp.set_lookback(int(TAIL_SYMBOLS * 1.25 * self.dsp.sps))
            return 0
        now = self.clock()
        if now >= self._next:
            self._next = now + INTERVAL_SEC
            self._active = {c for c in channels if now - self._last_detect(c) <= ACTIVE_SEC}
            # Channels a busy round left over go first, so every call gets its turn.
            waiting = set(self._queue)
            self._queue.extend(c for c in (channels if include_idle else sorted(self._active)) if c not in waiting)
        tail = int(TAIL_SYMBOLS * self.dsp.sps)
        sent = 0
        for _ in range(min(PER_CALL, len(self._queue))):
            channel = self._queue.popleft()
            if channel not in channels:
                continue
            eye = eye_image(self.dsp.lookback_tail(channel, tail), self.dsp.sps)
            if eye is not None and self.publisher.publish(channel_id=channel,
                                                          payload_dict=eye_payload(eye, channel in self._active)):
                sent += 1
        return sent
