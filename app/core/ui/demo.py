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
"""Deterministic display-only simulation; never opens radio/audio hardware."""
import numpy as np
from core.rf.channel_plan import FULL_351_CENTER_HZ
from core.ui.replay import (Cell, Frame, DisplayDetails, OPEN, VOICE, DATA, CONTROL, KEY, UNKNOWN, MUTED, DQPSK, PENDING, REPLAYING, MISMATCH, EXCLUDED)

def demo_frames(channels, seconds=30., fps=10., bins=4096, center=FULL_351_CENTER_HZ, rate=800000.):
    rng = np.random.default_rng(98011)
    frequencies = center + (np.arange(bins) / bins - .5) * rate
    for index in range(round(seconds * fps)):
        t = index / fps
        db = rng.normal(-104, 1.7, bins)
        cells = []
        for c in channels:
            active = ((int(t * .6) + c.slot * 7) % 17) < 10
            modes = [VOICE, DATA, CONTROL, OPEN, KEY, UNKNOWN, MUTED, DQPSK, PENDING, REPLAYING, MISMATCH, EXCLUDED]
            mode = modes[c.slot % len(modes)]
            crc = [96., 71., 32., -1.][(c.slot + int(t / 4)) % 4]
            audio = {VOICE:'Playing',DATA:'Data',KEY:'Key required',UNKNOWN:'UNKNOWN',MUTED:'CRC muted',
                     DQPSK:'DQPSK',PENDING:'Call state pending',REPLAYING:'Replaying from start',
                     MISMATCH:'Key mismatch',EXCLUDED:'Excluded'}.get(mode,'Idle')
            details = DisplayDetails('Sync Burst' if active and mode == CONTROL else 'Voice', audio if active else 'Idle',
                                     'key=00000 | Idle', f"UC {c.slot%512:03d}  MK {c.slot%256:03d}  " + ('秘話' if mode == KEY else '平文'),
                                     (index % 10) / fps)
            cells.append(Cell(active, active and mode == VOICE, mode if active else 0,
                              mode in (KEY, REPLAYING), crc if active else -1., c.slot % 512, c.slot % 256, f'{c.slot:09X}', details))
            if active:
                peak = -48. - c.slot % 17 + 3 * np.sin(t + c.slot)
                tone = peak - ((frequencies - c.frequency) / 1500) ** 2 * 12
                db = np.maximum(db, tone)
        yield Frame(t, tuple(cells), db.astype(np.float32))
