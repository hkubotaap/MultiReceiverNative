# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Conservative input-level controller for SDRs without hardware AGC.

The wideband IQ level is a headroom indicator, not a measure of decoded voice
quality. Reduce gain quickly on overload and raise it slowly when the input is
consistently quiet, so short transmissions do not make the receiver pump.

A strong nearby transmitter is the exception to "raise slowly": the gain it
forced down was fine before it keyed up, so FastRestore returns to that gain
as soon as the level shows the strong signal has gone, instead of climbing
back 2 dB every 3 s (about 30 s for a 20 dB dip, with weak stations lost).
"""

import math

OVERLOAD_CLIP_FRACTION = 0.001
OVERLOAD_RMS_DBFS = -18.0
# Return to the pre-overload gain only if the level, re-scaled to that gain,
# would sit at least 6 dB below the overload line.
FAST_RESTORE_MAX_DBFS = OVERLOAD_RMS_DBFS - 6.0
QUIET_RMS_DBFS = -36.0             # below this for QUIET_WINDOWS windows: raise the gain
QUIET_WINDOWS = 3
FAST_RESTORE_CALM_WINDOWS = 2      # measured 1 s windows in a row
RESTORE_FAIL_WINDOWS = 3           # an overload this soon after a restore means it failed
RESTORE_BLOCK_WINDOWS = 30         # then climb back slowly for a while instead

# 通話中は上げない (opt-in call_hold): every gain step briefly upsets the demodulators of
# all channels, so while a transmission is on the air the controller only acts on real
# clipping at once. A merely hot level must persist HOT_CALL_WINDOWS windows, and quiet
# raises wait until the band is idle. FastRestore is not held: it fires only once the
# strong signal has left, and returning the sensitivity is what weak calls need.
# Fast clip cut: the 1 s windows let a nearby transmitter clip the ADC for up to a second
# (live 2026-10-23: 6-11 frames lost at the head of a nearby call) before the first -8 dB,
# and up to 3 s for a 24 dB dip. A 0.1 s check cuts as soon as the clipping shows. Its
# threshold is the same clipped-sample count as a 1 s window's (0.1% of 1 s = 1% of
# 0.1 s), so it only acts sooner, never on anything the 1 s window would have ignored.
FAST_CLIP_TICK_SECONDS = 0.1
FAST_CLIP_FRACTION = OVERLOAD_CLIP_FRACTION * 10
FAST_CLIP_SETTLE_SECONDS = 0.25    # samples from before a cut are still in the pipeline

CALL_SYNC_RATE = 6.0              # sync words/s on one channel = a transmission (as core.rf.freq_error)
CALL_TAIL_WINDOWS = 3              # still "in a call" this many windows after the last busy one
HOT_CALL_WINDOWS = 2


class CallActivity:
    """Whether any channel carries a transmission, from the sync correlator's per-channel counts."""

    def __init__(self):
        self._last = None
        self._last_at = None
        self._tail = 0

    def update(self, counts, now, counted=None):
        """``counted``: the channel indexes whose transmissions count (None: all)."""
        counts = list(counts)
        busy = False
        if self._last is not None and len(self._last) == len(counts) and now > self._last_at:
            elapsed = now - self._last_at
            # A band switch zeroes the counters: a negative difference is not activity.
            busy = any((new - old) / elapsed >= CALL_SYNC_RATE
                       for channel, (new, old) in enumerate(zip(counts, self._last))
                       if counted is None or channel in counted)
        self._last, self._last_at = counts, now
        self._tail = CALL_TAIL_WINDOWS if busy else max(0, self._tail - 1)
        return self._tail > 0


class FastRestore:
    """Remember the gain from before an overload and go back to it quickly.

    ``total`` maps a gain value to dB (identity for a single gain stage,
    ``HackRFGains.total_db`` for HackRF) so the same logic serves both.
    """

    def __init__(self, total=float):
        self._total = total
        self._block = 0
        self._watch = 0
        self.clear()

    def clear(self):
        self.saved = None
        self._calm = 0

    def tick(self):
        """Call once per measured window."""
        self._block = max(0, self._block - 1)
        self._watch = max(0, self._watch - 1)

    def on_overload(self, gains):
        if self._watch:
            # The restored gain overloaded straight away: the strong signal is
            # still around (e.g. a pause mid-transmission). Stop bouncing.
            self._block = RESTORE_BLOCK_WINDOWS
            self._watch = 0
        if self.saved is None:
            self.saved = gains
        self._calm = 0

    def check(self, gains, rms_dbfs, clipped_fraction):
        """The gain to restore now, or None."""
        if self.saved is None:
            return None
        if self._total(gains) >= self._total(self.saved):
            self.clear()   # the slow climb already got back
            return None
        predicted = rms_dbfs + self._total(self.saved) - self._total(gains)
        if self._block or clipped_fraction > 0 or predicted > FAST_RESTORE_MAX_DBFS:
            self._calm = 0
            return None
        self._calm += 1
        if self._calm < FAST_RESTORE_CALM_WINDOWS:
            return None
        target = self.saved
        self.clear()
        self._watch = RESTORE_FAIL_WINDOWS
        return target


# What the last update() decided and why, for the GUI's ゲインの動き view:
# clip / hot (overload, down), quiet (raise), quiet_wait (quiet, counting), restore (back to the
# pre-overload gain), hold (comfortable level), limit (a step the gain range did not allow),
# ceiling (down to the user's 上限ゲイン), hot_wait / call_hold (call_hold deferring a step).
DECISIONS = ("clip", "hot", "quiet", "quiet_wait", "restore", "hold", "limit", "amp_on", "amp_off",
             "ceiling", "hot_wait", "call_hold")


class AutoGainController:
    def __init__(self, gain_db, minimum_db=0.0, maximum_db=100.0):
        self.minimum_db = float(minimum_db)
        self.maximum_db = self._range_max_db = float(maximum_db)
        self.gain_db = self._clamp(gain_db)
        self._quiet_windows = 0
        self._hot_windows = 0
        self._restore = FastRestore()
        self.call_hold = False
        self.decision = None   # see DECISIONS

    @property
    def quiet_windows(self):
        return self._quiet_windows

    @property
    def ceiling_db(self):
        """The user's 上限ゲイン, or None."""
        return None if self.maximum_db == self._range_max_db else self.maximum_db

    def set_ceiling(self, ceiling_db):
        """上限ゲイン: never raise above this (None/NaN/<= 0: the device's range).

        Above a certain gain, noise and intermodulation grow faster than the
        signal; ゲイン比較 shows where that is for an antenna, and the quiet
        climb otherwise ends at the top of the range.
        """
        if ceiling_db is None or not math.isfinite(ceiling_db) or ceiling_db <= 0:
            self.maximum_db = self._range_max_db
        else:
            self.maximum_db = max(self.minimum_db, min(self._range_max_db, float(ceiling_db)))

    @property
    def restore_target_db(self):
        """The pre-overload gain FastRestore waits to return to, or None."""
        return None if self._restore.saved is None else float(self._restore.saved)

    def _clamp(self, gain_db):
        return max(self.minimum_db, min(self.maximum_db, float(gain_db)))

    def reset(self, gain_db):
        # Only called for a manual change or a failed write: forget the episode.
        # Only the device's range: a gain above the ceiling is taken down by update().
        self.gain_db = max(self.minimum_db, min(self._range_max_db, float(gain_db)))
        self._quiet_windows = self._hot_windows = 0
        self._restore.clear()

    def fast_clip(self):
        """Clipping seen in a short window between the 1 s updates: -8 dB now, as update() would."""
        self._quiet_windows = self._hot_windows = 0
        self._restore.on_overload(self.gain_db)
        next_gain = self._clamp(self.gain_db - 8.0)
        if next_gain == self.gain_db:
            self.decision = "limit"
            return None
        self.gain_db = next_gain
        self.decision = "clip"
        return next_gain

    def update(self, rms_dbfs, clipped_fraction, call_active=False):
        """Return a new gain only when a measured one-second window calls for it.

        ``call_active``: some channel carries a transmission now (CallActivity);
        it changes anything only with ``call_hold`` on.
        """
        if not math.isfinite(rms_dbfs) or not math.isfinite(clipped_fraction):
            return None
        if clipped_fraction < 0 or clipped_fraction > 1:
            return None
        self._restore.tick()
        hold = self.call_hold and call_active

        if self.gain_db > self.maximum_db:
            # The ceiling was just lowered below the gain in use.
            self._quiet_windows = self._hot_windows = 0
            self.gain_db = self.maximum_db
            self.decision = "ceiling"
            return self.gain_db
        if clipped_fraction >= OVERLOAD_CLIP_FRACTION:
            self._quiet_windows = self._hot_windows = 0
            self._restore.on_overload(self.gain_db)
            step, self.decision = -8.0, "clip"
        elif rms_dbfs > OVERLOAD_RMS_DBFS:
            self._quiet_windows = 0
            self._hot_windows += 1
            if hold and self._hot_windows < HOT_CALL_WINDOWS:
                self.decision = "hot_wait"
                return None
            self._hot_windows = 0
            self._restore.on_overload(self.gain_db)
            step, self.decision = -4.0, "hot"
        else:
            self._hot_windows = 0
            restored = self._restore.check(self.gain_db, rms_dbfs, clipped_fraction)
            if restored is not None and self._clamp(restored) > self.gain_db:
                self._quiet_windows = 0
                self.gain_db = self._clamp(restored)
                self.decision = "restore"
                return self.gain_db
            if rms_dbfs < QUIET_RMS_DBFS:
                self._quiet_windows += 1
                if self._quiet_windows < QUIET_WINDOWS:
                    self.decision = "quiet_wait"
                    return None
                if self.gain_db >= self.maximum_db:
                    self._quiet_windows = 0
                    self.decision = "limit"
                    return None
                if hold:
                    # Raise as soon as the band is idle again.
                    self._quiet_windows = QUIET_WINDOWS
                    self.decision = "call_hold"
                    return None
                self._quiet_windows = 0
                step, self.decision = 2.0, "quiet"
            else:
                self._quiet_windows = 0
                self.decision = "hold"
                return None

        next_gain = self._clamp(self.gain_db + step)
        if next_gain == self.gain_db:
            self.decision = "limit"
            return None
        self.gain_db = next_gain
        return next_gain
