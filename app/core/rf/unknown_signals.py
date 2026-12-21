# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Channels carrying a signal that is not STD-T98: the waterfall's "?" marker.

From the spectrum tap's frames (10/s): a channel well above the noise floor
(core.rf.channel_energy) with no STD-T98 sync word lately and no confirmed
DQPSK data is "unknown" -- another mode, a carrier, interference, or an
STD-T98 station too weak to sync. Nothing is decoded; it only says that
something is on the air there. Publishes ``{"unknown_signals": {"<ch>": dB}}``.
"""
import time

import numpy as np

from core.rf.channel_energy import channel_powers, loud_channels

ON_FRAMES = 3            # loud this many frames in a row (0.3 s) before it is shown
OFF_SECONDS = 0.5        # ...and kept this long after it goes quiet
SYNC_RECENT_SEC = 1.0    # an STD-T98 sync this recent: an ordinary call, not unknown
PUBLISH_SECONDS = 1.0    # also re-sent unchanged, so a stale GUI view clears


class UnknownSignalTracker:
    """Pure logic: which channels to mark, with on/off hysteresis."""

    def __init__(self, channel_count=0):
        self.reset(channel_count)

    def reset(self, channel_count):
        self.channel_count = int(channel_count)
        self._above = np.zeros(self.channel_count, dtype=int)
        self._last_loud = {}
        self.marked = {}     # channel index -> dB above the noise floor

    def update(self, powers_db, excluded, now):
        """``excluded``: channel indexes with a recent STD-T98 sync or confirmed DQPSK data."""
        powers = np.asarray(powers_db, dtype=np.float64)[:self.channel_count]
        loud, floor = loud_channels(powers)
        loud[[channel for channel in excluded if channel < len(loud)]] = False
        self._above = np.where(loud, self._above + 1, 0)
        for channel in np.flatnonzero(self._above >= ON_FRAMES):
            self._last_loud[int(channel)] = now
        for channel in np.flatnonzero(loud):
            if int(channel) in self._last_loud:
                self._last_loud[int(channel)] = now
        for channel in list(self._last_loud):
            if channel in excluded or now - self._last_loud[channel] > OFF_SECONDS:
                del self._last_loud[channel]
        self.marked = {channel: round(float(powers[channel] - floor), 1) for channel in sorted(self._last_loud)}
        return self.marked


def attach_unknown_signals(tb, publisher, known_data=lambda: set()):
    """Hook the tracker to ``tb.spectrum_tap``; ``known_data()`` gives DQPSK-confirmed channel indexes."""
    tracker = UnknownSignalTracker(tb.num_channels)
    state = {"sent": None, "sent_at": 0.0, "count": tb.num_channels, "center": tb.rf_freq}

    def on_spectrum(db, sample_rate, now):
        if (tb.num_channels, tb.rf_freq) != (state["count"], state["center"]):   # a live band switch
            state["count"], state["center"] = tb.num_channels, tb.rf_freq
            tracker.reset(tb.num_channels)
        spacing = tb.config.channelizer.channel_spacing
        from core.rf.channel_plan import channel_frequency_offsets
        offsets = channel_frequency_offsets(tb.rf_freq, spacing, tb.num_channels)
        powers = channel_powers(db, sample_rate, offsets)
        correlator = tb.sync_word_corr
        excluded = {index for index in range(tb.num_channels)
                    if now - correlator.last_detect_at[index] <= SYNC_RECENT_SEC} | set(known_data())
        marked = {str(index + 1): value for index, value in tracker.update(powers, excluded, now).items()}
        if marked != state["sent"] or now - state["sent_at"] >= PUBLISH_SECONDS:
            publisher.publish(payload_dict={"unknown_signals": marked})
            state["sent"], state["sent_at"] = marked, now

    tb.spectrum_tap.listeners.append(on_spectrum)
    return tracker
