# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Writes native_ui/audio/playback_tables.inc: the tables the C playback core (native_ui/src/playback_core.c) takes from Python today, as the bytes of a JSON
document for the C++ audio service: the codec's interleave and T49 tables, the decay gains, the high-band shelf gains, the largest filled run and the
polyphase filter of the 8 kHz -> 48 kHz interpolation. tests/test_audio_playback_native.py regenerates it and fails when the checked-in file is stale."""
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
OUTPUT = APP.parent / "native_ui" / "audio" / "playback_tables.inc"


def table():
    from core.audio import independent_ambe, listening_dsp
    from core.audio.voice_playback import UPSAMPLE_TAPS_PER_PHASE, _interpolation_filter
    from core.protocol.voice_gaps import MAX_FILLED_FRAMES
    import importlib
    module = independent_ambe._load()
    fast = importlib.import_module(module.__name__ + ".fast")
    return {
        "interleave": [value for cell in module.bitio.T.INTERLEAVE for pair in cell for value in pair],
        "t49_q": list(module.bitio.T49_Q),
        "decay": [float(gain) for gain in listening_dsp._decay_gains()],
        "shelf": [float(fast.shelf_gain(False)), float(fast.shelf_gain(True))],
        "max_filled": int(MAX_FILLED_FRAMES),
        "dibit36": int(fast.FORMAT_CODES["DIBIT36"]),
        "interpolation6": [[float(x) for x in row] for row in _interpolation_filter(6)],
        "taps_per_phase": int(UPSAMPLE_TAPS_PER_PHASE),
    }


def render():
    data = json.dumps(table(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    rows = [", ".join(str(b) for b in data[i:i + 24]) for i in range(0, len(data), 24)]
    return ",\n".join(rows) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(OUTPUT)
