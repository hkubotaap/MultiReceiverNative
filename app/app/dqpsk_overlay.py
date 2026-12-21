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
"""π/4-DQPSK data transmissions shown as channel activity.

The DQPSK branches report per target frequency (``{"dqpsk": snapshot}``), not
per channel, and their signal never opens the STD-T98 4FSK chain of the same
channel. Here each target is matched to the raster column on its frequency
and, after a confirmed burst (validated PICH or CRC-passing packet), folded
into that channel's ``ChannelView`` as an open channel with ``audio_status``
DQPSK_STATUS. The waterfall and the usage monitor take that dict; the channel
cards keep the decoder's own view.

The burst gate itself opens on plain noise, so its ``active`` flag is not
used: a burst is shown only once decoding confirmed it, for its own length.
"""
from dataclasses import replace

from app.usage_monitor import DATA_STATUS as DQPSK_STATUS
from core.pipeline.multi_stack_dashboard import ChannelView

# A confirmed burst is shown for its length, at least HOLD_SEC (the GUI samples
# every 100 ms, the waterfall every 0.5 s) and at most MAX_HOLD_SEC (the gate
# can hold a real burst inside a 10 s acquisition of noise).
HOLD_SEC = 0.5
MAX_HOLD_SEC = 3.0
# Targets are typed in MHz; a raster column within this distance is the channel.
MATCH_TOLERANCE_HZ = 1000


class DqpskActivity:
    """Which DQPSK targets are on the air, from the latest status per frequency."""

    def __init__(self):
        self._seen = {}   # frequency -> (confirmed bursts counted, shown until)

    def update(self, states, now):
        """``{frequency_hz: state}`` of the targets on the air at ``now`` (monotonic)."""
        on_air = {}
        for frequency, state in states.items():
            bursts = state.get("confirmed_bursts", 0)
            counted, until = self._seen.get(frequency, (bursts, None))
            if bursts > counted:   # a restarted count (new backend) is not a burst
                until = now + min(MAX_HOLD_SEC, max(HOLD_SEC, float(state.get("burst_seconds") or 0.0)))
            self._seen[frequency] = (bursts, until)
            if until is not None and now <= until:
                on_air[frequency] = state
        return on_air

    def clear(self):
        self._seen.clear()


def column_for(columns, frequency_hz):
    """The column on ``frequency_hz``, or None outside the raster."""
    best = min((column for column in columns if column.frequency_hz),
               key=lambda column: abs(column.frequency_hz - frequency_hz), default=None)
    if best is None or abs(best.frequency_hz - frequency_hz) > MATCH_TOLERANCE_HZ:
        return None
    return best


UNKNOWN_STATUS = "UNKNOWN"
# The backend re-sends the unknown-signal set every second; older than this is stale.
UNKNOWN_STALE_SEC = 2.5


def with_unknown(channels, unknown, received_at, now):
    """``channels`` plus a "?" view for each channel the backend marks as an unknown signal.

    Waterfall only: such a channel carries no identity, so the usage monitor
    would only count it as CSM不明. A channel already open keeps its own view.
    """
    if not unknown or now - received_at > UNKNOWN_STALE_SEC:
        return channels
    merged = dict(channels)
    for channel_id, above in unknown.items():
        view = merged.get(channel_id)
        if view is not None and view.rx_status == "OPEN":
            continue
        merged[channel_id] = replace(
            view or ChannelView(channel_id), rx_status="OPEN", protocol_status=UNKNOWN_STATUS,
            audio_status=UNKNOWN_STATUS, csm=None, sacch=None, crc_percent=None, playback_active=False,
            signal_db=above)
    return merged


def with_dqpsk(channels, columns, on_air):
    """``channels`` plus an open DQPSK view for each target on the air.

    A channel already open for STD-T98 keeps its own view.
    """
    if not on_air:
        return channels
    merged = dict(channels)
    for frequency, state in on_air.items():
        column = column_for(columns, frequency)
        if column is None:
            continue
        view = merged.get(column.channel_id)
        if view is not None and view.rx_status == "OPEN":
            continue
        merged[column.channel_id] = replace(
            view or ChannelView(column.channel_id), rx_status="OPEN", protocol_status=DQPSK_STATUS,
            audio_status=DQPSK_STATUS, csm=state.get("burst_csm"), sacch=None, crc_percent=None,
            playback_active=False)
    return merged
