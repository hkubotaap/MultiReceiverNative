# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The display snapshot's cell records in C (display_codec_py.c) against the Python struct packing."""
import random

import numpy as np
import pytest

from core.ui import controller
from core.ui.replay import Cell, Channel, DisplayDetails, Frame

pytestmark = pytest.mark.skipif(controller._display_codec() is None, reason="display codec not built")


def python_snapshot(channels, frame, center, rate):
    saved = controller._DISPLAY_CODEC[:]
    controller._DISPLAY_CODEC[:] = [None]
    try:
        return controller.encode_snapshot(channels, frame, center, rate)
    finally:
        controller._DISPLAY_CODEC[:] = saved


def outcome(function, *args):
    try:
        return ("ok", function(*args))
    except Exception as exc:          # the same exception, type and message
        return ("error", type(exc), str(exc))


TEXTS = ["", "Voice", "Key required", "受信中", "key=00000 | Idle", "UC 012  MK 003  平文", "x" * 255, "y" * 254 + "é"]


def random_cell(rng):
    details = None if rng.random() < 0.2 else DisplayDetails(
        rng.choice(TEXTS), rng.choice(TEXTS), rng.choice(TEXTS), rng.choice(TEXTS),
        rng.choice([0.0, 0.25, 3.5, 1e6, 7]))
    return Cell(rng.choice([True, False]), rng.choice([True, False]), rng.randrange(13), rng.choice([True, False]),
                rng.choice([-1.0, 0.0, 100.0, 97.5, 33.333333333, 50, -1]), rng.choice([0, 12, 511, 65535]),
                rng.choice([0, 3, 65535]), rng.choice(["", "12345", "ABCDEF0123", "x" * 15, "局"]), details)


def bad_cell(rng):
    cell = random_cell(rng)
    kind = rng.randrange(10)
    fields = dict(cell.__dict__)
    if kind == 0:
        fields["csm"] = "x" * 16
    elif kind == 1:
        fields["csm"] = "a\0b"
    elif kind == 2:
        fields["mode"] = 13
    elif kind == 3:
        fields["crc"] = float("nan")
    elif kind == 4:
        fields["crc"] = 100.5
    elif kind == 5:
        fields["user"] = 65536
    elif kind == 6:
        fields["details"] = DisplayDetails("x" * 256, "", "", "", 1.0)
    elif kind == 7:
        fields["details"] = DisplayDetails("", "", "", "", -1.0)
    elif kind == 8:
        fields["receiving"] = 2.0
    else:
        fields["csm"] = "\udc80"
    return Cell(**fields)


@pytest.mark.parametrize("seed", range(10))
def test_snapshot_bytes_match_the_python_packing(seed):
    rng = random.Random(seed)
    channels = tuple(Channel(i + 1, i + 1, rng.choice(["CH", "468中継", "g" * 31]), 351.2e6 + 6250 * i)
                     for i in range(rng.randrange(1, 129)))
    for step in range(20):
        cells = [random_cell(rng) for _ in channels]
        if rng.random() < 0.3:
            cells[rng.randrange(len(cells))] = bad_cell(rng)
        frame = Frame(rng.random() * 100, tuple(cells), np.random.default_rng(step).normal(-90, 5, 4096))
        got = outcome(controller.encode_snapshot, channels, frame, 351.3e6, 800000.0)
        expected = outcome(python_snapshot, channels, frame, 351.3e6, 800000.0)
        assert got == expected


def test_the_c_path_is_used_for_ordinary_cells():
    channels = (Channel(1, 1, "CH", 351.2e6),)
    cell = Cell(True, False, 2, False, 97.5, 12, 3, "12345", DisplayDetails("Voice", "Playing", "key=00000 | Idle", "UC", 1.5))
    assert controller._display_codec().encode_cells((cell,)) is not NotImplemented
    assert controller._display_codec().encode_cells((Cell(csm="x" * 16),)) is NotImplemented
