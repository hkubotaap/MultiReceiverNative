# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Writes native_ui/audio/engine_ids.inc: the playback engine ids core.audio.vocoders.engine_ids accepts, as the bytes of a JSON document for the
C++ audio service (its settings file reader keeps a stored engine only when it is one of these). tests/test_audio_settings_native.py regenerates it
and fails when the checked-in file is stale."""
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
OUTPUT = APP.parent / "native_ui" / "audio" / "engine_ids.inc"


def table():
    from core.audio.vocoders import engine_ids
    return {"ambe": sorted(engine_ids("ambe")), "ralcwi": sorted(engine_ids("ralcwi"))}


def render():
    data = json.dumps(table(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    rows = [", ".join(str(b) for b in data[i:i + 24]) for i in range(0, len(data), 24)]
    return ",\n".join(rows) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(OUTPUT)
