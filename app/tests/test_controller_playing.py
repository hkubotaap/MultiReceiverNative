# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_playing.exe against Controller._playing_tick: the levels of the channels being played (status bar)."""
import json
from pathlib import Path
import random
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_playing.exe", NATIVE / "build" / "controller_playing.exe",
                        NATIVE / "build" / "Release" / "controller_playing.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_playing.exe is not built")
sys.path.insert(0, str(APP))


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def python_side(channels, slot_frequency, steps):
    from app.channel_column import Column
    from app.station_quality import ChannelLevels
    from core.rf.channel_plan import channel_labels
    from core.ui.controller import Controller
    from core.ui.replay import Cell, Channel
    members = [Channel(c["slot"], c["number"], c["group"], c["frequency"]) for c in channels]
    columns = [Column(c.slot, c.number, c.group, c.frequency) for c in members]
    published = []
    stub = SimpleNamespace(channels=members, channel_levels=ChannelLevels(), _call_levels={}, _was_receiving={}, playing_levels=[],
                           _playing_published=0., slot_frequency=dict(slot_frequency), _usage_columns=lambda: columns,
                           _publish_status=lambda: published.append(True))
    out = []
    for step in steps:
        published.clear()
        frame = SimpleNamespace(cells=[Cell(receiving=c["receiving"], playing=c["playing"]) for c in step["cells"]])
        Controller._playing_tick(stub, frame, step["spectrum"], step["now"])
        out.append({"changed": bool(published), "items": json.loads(json.dumps(stub.playing_levels))})
    return {str(slot): label for slot, label in channel_labels({str(s): f for s, f in slot_frequency}).items()}, out


def spectrum(rng, center, rate, sequence):
    from core.rf.spectrum import encode
    db = (np.asarray([rng.gauss(-95, 6) for _ in range(4096)], dtype=np.float32))
    for _ in range(rng.randint(0, 8)):    # a few carriers
        at = rng.randrange(4096)
        db[max(0, at - 6):at + 6] += rng.uniform(10, 50)
    return encode(db, sequence, center, rate)


def scenario(rng, band):
    from core.rf.channel_plan import BANDS_BY_KEY
    plan = BANDS_BY_KEY[band]
    channels = [dict(slot=c.slot_id, number=c.channel_number, group=c.group, frequency=float(c.frequency_hz)) for c in plan.channels]
    slot_frequency = [(c.slot_id, int(c.frequency_hz)) for c in plan.channels]
    if rng.random() < .3:   # a raster that is no band: the labels are CHxx of the slot
        slot_frequency = slot_frequency[: len(slot_frequency) // 2]
        channels = channels[: len(channels) // 2]
    center, rate = float(plan.center_hz), 800000.0
    receiving = [False] * len(channels)
    steps, now, sequence = [], 100.0, 0
    for _ in range(80):
        now += rng.choice([0.05, 0.1, 0.2, 0.45, 0.6])
        for i in range(len(channels)):
            if rng.random() < .15:
                receiving[i] = not receiving[i]
        playing = {rng.randrange(len(channels)) for _ in range(rng.randint(0, 6))}
        cells = [dict(receiving=receiving[i], playing=i in playing) for i in range(len(channels))]
        if rng.random() < .7:
            sequence += 1
        state = None if rng.random() < .05 else spectrum(rng, center, rate, sequence)
        steps.append(dict(now=now, cells=cells, spectrum=state))
    return channels, slot_frequency, steps


@pytest.mark.parametrize("seed", range(6))
def test_matches_the_python_playing_tick(seed):
    rng = random.Random(seed)
    from core.rf.channel_plan import BANDS
    band = rng.choice([b.key for b in BANDS if 8 <= b.count <= 128])
    channels, slot_frequency, steps = scenario(rng, band)
    expected_labels, expected = python_side(channels, slot_frequency, steps)
    result = native(dict(custom_bands="", slot_frequency=[list(p) for p in slot_frequency], channels=channels, steps=steps))
    assert result["ok"], result
    assert result["labels"] == expected_labels
    assert [s["changed"] for s in result["steps"]] == [s["changed"] for s in expected]
    assert [s["items"] for s in result["steps"]] == [s["items"] for s in expected]
    assert any(s["items"] for s in expected), "the scenario never played a channel"
