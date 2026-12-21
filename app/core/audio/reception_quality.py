# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Count actual received/missing voice blocks independently of playback muting."""
from collections import deque
import time
import uuid
import math


WINDOW_BLOCKS = 100  # two seconds at 20 ms, including missing/unknown slots
# Playback muting looks at the last 0.5 s (core/audio/voice_playback.py QUALITY_*); the
# 2 s window above stays the displayed reception rate.
SHORT_WINDOW_BLOCKS = 25
SHORT_WINDOW_MIN_BLOCKS = 10
COUNT_FIELDS = ("received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown")


class _Counters(dict):
    """Preserve mutable dict behavior; explicit edits opt this stream out of C."""
    dirty=False
    def __setitem__(self,key,value):self.dirty=True;super().__setitem__(key,value)
    def __delitem__(self,key):self.dirty=True;super().__delitem__(key)
    def clear(self):self.dirty=True;super().clear()
    def pop(self,*args):self.dirty=True;return super().pop(*args)
    def popitem(self):self.dirty=True;return super().popitem()
    def setdefault(self,*args):self.dirty=True;return super().setdefault(*args)
    def update(self,*args,**kwargs):self.dirty=True;super().update(*args,**kwargs)
    def __ior__(self,value):self.update(value);return self


class ReceptionQuality:
    def __init__(self, native=True):
        self.session = uuid.uuid4().hex
        self.started = time.monotonic()
        self.updated = self.started
        self.csm = ""
        self.counts = _Counters(dict.fromkeys(COUNT_FIELDS, 0))
        self._original_counts = self.counts
        self.max_gap_ms = 0
        self._window = deque(maxlen=WINDOW_BLOCKS)
        self._short_window = deque(maxlen=SHORT_WINDOW_BLOCKS)
        from core.audio.reception_native import create
        self._native = create() if native and (WINDOW_BLOCKS,SHORT_WINDOW_BLOCKS,SHORT_WINDOW_MIN_BLOCKS)==(100,25,10) else None
        self.revision = self.published_revision = 0

    def observe(self, quality, bad_blocks):
        quality = quality or {}
        if self._native is not None:
            if not isinstance(bad_blocks,(list,tuple)):
                bad_blocks=tuple(bad_blocks)
            if (self.counts is not self._original_counts or self._original_counts.dirty
                    or self.max_gap_ms!=self._native.state.max_gap_ms):
                self._materialize()
            elif self._native.observe(quality,bad_blocks):
                dict.update(self.counts,zip(COUNT_FIELDS,self._native.state.counts))
                self.max_gap_ms=int(self._native.state.max_gap_ms)
                self.csm=str(quality.get("csm") or self.csm)
                self.updated=time.monotonic();self.revision+=1
                return
            else:
                self._materialize()  # Overflow: retain Python arbitrary-sized counters.
        missed = quality.get("missed")
        known = type(missed) is int and missed >= 0
        self.counts["loss_unknown"] += not known
        if self.counts["received"] and known and missed:
            self.counts["lost"] += missed
            self.max_gap_ms = max(self.max_gap_ms, missed * 80)
            self._push(*[0] * min(WINDOW_BLOCKS, missed * 4))
        self.counts["received"] += 1
        self.csm = str(quality.get("csm") or self.csm)
        self.updated = time.monotonic()
        self.revision += 1
        mode, parity = quality.get("mode", 3), quality.get("parity_ok", True)
        for index, bad in enumerate(bad_blocks):
            if not parity or type(mode) is not int or mode not in (0, 1, 2, 3, 4):
                self.counts["unknown"] += 1
                self._push(0)
            elif mode in ((2, 3) if index < 2 else (1, 3)):
                if bad is None:
                    self.counts["fec_unknown"] += 1
                    self._push(None)
                else:
                    self.counts["voice"] += 1
                    self.counts["fec_bad"] += bool(bad)
                    self._push(int(not bad) if known else None)

    def _push(self, *values):
        self.window.extend(values)
        self.short_window.extend(values)

    def _materialize(self):
        if self._native is not None:
            values=self._native.values()
            self._window=deque(values,maxlen=WINDOW_BLOCKS)
            self._short_window=deque(values[-SHORT_WINDOW_BLOCKS:],maxlen=SHORT_WINDOW_BLOCKS)
            self._native=None

    @property
    def window(self):
        # Exposing a mutable deque preserves legacy readers/writers by switching
        # this instance to the reference path before handing out the live view.
        if self._native is not None:self._materialize()
        return self._window

    @window.setter
    def window(self,value):self._materialize();self._window=value

    @property
    def short_window(self):
        if self._native is not None:self._materialize()
        return self._short_window

    @short_window.setter
    def short_window(self,value):self._materialize();self._short_window=value

    @property
    def short_percent(self):
        """Good-block share of the last 0.5 s, or None (too few blocks, or unknown ones)."""
        if self._native is not None:return self._native.short_percent
        window = self.short_window
        if len(window) < SHORT_WINDOW_MIN_BLOCKS or any(value is None for value in window):
            return None
        return 100 * sum(window) / len(window)

    @property
    def percent(self):
        if self._native is not None:return self._native.percent
        if not self.window or any(value is None for value in self.window):
            return None
        return 100 * sum(self.window) / len(self.window)

    def snapshot(self):
        return {"session": self.session, "started": self.started, "updated": self.updated, "csm": self.csm,
                **self.counts, "max_gap_ms": self.max_gap_ms, "window_percent": self.percent}


def quality_percent(counts):
    if not counts or counts.get("loss_unknown") or counts.get("fec_unknown"):
        return None
    expected = counts["voice"] + counts["unknown"] + counts["lost"] * 4
    return 100 * (counts["voice"] - counts["fec_bad"]) / expected if expected else None


def validated_snapshot(value):
    if not isinstance(value, dict) or not isinstance(value.get("session"), str) or not value["session"]:
        return None
    if any(type(value.get(key)) is not int or value[key] < 0 for key in COUNT_FIELDS + ("max_gap_ms",)):
        return None
    if value["fec_bad"] > value["voice"] or value["loss_unknown"] > value["received"]:
        return None
    if any(type(value.get(key)) not in (int, float) or not math.isfinite(value[key]) for key in ("started", "updated")):
        return None
    if value["updated"] < value["started"] or not isinstance(value.get("csm"), str):
        return None
    return dict(value)
