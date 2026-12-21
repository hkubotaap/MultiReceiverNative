# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""FEC-checked, non-overlapping model blocks from raw recorded bursts."""
import numpy as np

from core.audio.ambe_adapter import fec_demod_with_errors

MIN_RECORDING_BURSTS = 4


def recording_blocks(frames, *, allow_short=False):
    """Five-burst model blocks, or short FEC-valid runs for library replay.

    With allow_short, fewer than two model blocks use complete FEC-valid
    runs instead, provided at least one run has four bursts. Include shorter
    runs as independent evidence, never concatenate across errors/boundaries
    or pad them for the fixed-size hybrid model.
    """
    segments, pending = [], []
    boundaries = getattr(frames, "boundaries", set())
    for index, burst in enumerate(frames):
        if index in boundaries and pending:
            segments.append(pending)
            pending = []
        reports = [fec_demod_with_errors(p) for p in burst]
        if len(reports) != 4 or any(r.bad for r in reports):
            if pending:
                segments.append(pending)
                pending = []
            continue
        packed = np.frombuffer(b"".join(r.payload for r in reports), dtype=np.uint8).reshape(4, 7)
        pending.append(np.unpackbits(packed, axis=1)[:, :49])
    if pending:
        segments.append(pending)
    result = []
    for segment in reversed(segments):
        end = len(segment)
        while end >= 5:
            result.append(np.vstack(segment[end - 5:end]))
            end -= 5
    if allow_short and len(result) < 2:
        if not any(len(segment) >= MIN_RECORDING_BURSTS for segment in segments):
            return []
        return [np.vstack(segment) for segment in reversed(segments)]
    return result
