# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Writes native_ui/controller/band_table.inc: the built-in receive bands (core.rf.channel_plan.BUILTIN_BANDS) as the bytes of a JSON
document for the C++ controller. test_controller_bands.py regenerates it and fails when the checked-in file is stale."""
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
OUTPUT = APP.parent / "native_ui" / "controller" / "band_table.inc"


def table():
    from core.rf import channel_plan as plan
    bands = []
    for band in plan.BUILTIN_BANDS:
        bands.append(dict(key=band.key, name=band.name, modulation=band.modulation, voice_codec=band.voice_codec,
                          channels=[[c.slot_id, c.group, c.channel_number, c.frequency_hz, c.note, c.usage, c.era] for c in band.channels]))
    return dict(spacing=plan.FULL_351_SPACING_HZ, pfb=plan.FULL_351_PFB_CHANNELS, full_count=plan.FULL_351_CHANNEL_COUNT,
                max_band_channels=plan.MAX_BAND_CHANNELS, bands=bands)


def render():
    data = json.dumps(table(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")   # a byte list: MSVC limits string literals to 16 KB
    rows = [", ".join(str(b) for b in data[i:i + 24]) for i in range(0, len(data), 24)]
    return ",\n".join(rows) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(OUTPUT)
