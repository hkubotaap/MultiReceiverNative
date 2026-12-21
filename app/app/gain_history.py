# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""ゲインの動き: the last 10 minutes of the RF backend's gain_state, kept by the controller.

The backend measures the wideband IQ level once a second (core/rf/auto_gain.py) and, in
software auto gain, decides from it: overload (clipping or above -18 dBFS) lowers the gain at
once, a quiet input (below -36 dBFS for 3 s) raises it 2 dB, and after a strong signal has
gone FastRestore returns to the pre-overload gain. Each second it reports the level and the
decision ({"gain_state": ...}). The controller keeps every report here, also while the window
is closed; the native window (native_ui/src/gain_window.cpp, gain_texts.cpp) puts them into
words and draws them, with auto_gain's thresholds sent along as ``limits``.
"""
import collections
import math

from core.rf.auto_gain import (FAST_RESTORE_MAX_DBFS, HOT_CALL_WINDOWS, OVERLOAD_CLIP_FRACTION,
                               OVERLOAD_RMS_DBFS, QUIET_RMS_DBFS, QUIET_WINDOWS)

HISTORY_SEC = 600.0
LIMITS = dict(overload=OVERLOAD_RMS_DBFS, quiet=QUIET_RMS_DBFS, restore=FAST_RESTORE_MAX_DBFS,
              clip_fraction=OVERLOAD_CLIP_FRACTION, quiet_windows=QUIET_WINDOWS, hot_call_windows=HOT_CALL_WINDOWS)


def valid_state(state):
    """A well-formed gain_state payload (as the RF backend sends it)."""
    if not isinstance(state, dict):
        return False
    for key in ("seq", "rms_dbfs", "clip", "gain_db"):
        value = state.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            return False
    return 0 <= state["clip"] <= 1 and isinstance(state.get("auto"), bool)


def _finite(state):
    """The report as sent: a non-finite number in an unchecked field becomes None, since the status
    is strict JSON (allow_nan=False) and must not fail on one odd report."""
    return {key: None if isinstance(value, float) and not math.isfinite(value) else value
            for key, value in state.items()}


class GainHistory:
    """The last HISTORY_SEC of gain_state, one entry per backend report (its ``seq``)."""

    def __init__(self):
        self.entries = collections.deque()   # (monotonic, state)
        self._last_seq = None

    def feed(self, state, now):
        if not valid_state(state) or state["seq"] == self._last_seq:
            return False
        self._last_seq = state["seq"]
        self.entries.append((now, dict(state)))
        while self.entries and now - self.entries[0][0] > HISTORY_SEC:
            self.entries.popleft()
        return True

    def clear(self):
        self.entries.clear()
        self._last_seq = None

    def latest(self):
        return self.entries[-1] if self.entries else None

    def view(self, now):
        """For the native window: the latest report (None before the first), the thresholds and the points
        [age s, dBFS, clip, gain, decision, step, squelch]."""
        latest = self.latest()
        return dict(state=_finite(latest[1]) if latest else None, limits=LIMITS,
                    points=[[round(now - t, 2), round(s["rms_dbfs"], 2), s["clip"], s["gain_db"], s.get("decision"),
                             s.get("step_db") or 0, s.get("squelch_db") if isinstance(s.get("squelch_db"), (int, float)) else None]
                            for t, s in ((t, _finite(s)) for t, s in self.entries)])
