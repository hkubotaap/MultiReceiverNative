# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_player.exe (keytool/player.cpp): decoding while playing, pause, seek and finishing, with the real waveOut device at volume 0."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_keytool_render_native as base  # noqa: E402

NATIVE = base.NATIVE
EXE = next((p for p in (NATIVE / "bin" / "keytool_player.exe", NATIVE / "build" / "keytool_player.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_player.exe is not built")


def run(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request, default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o)).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def options(tmp_path):
    return dict(base.AudioSettings(str(tmp_path / "none.json"), None).values, listen_preserve_audio=True, speaker_agc=False)


def test_a_recording_plays_to_its_end(tmp_path):
    files = base.recordings(2)
    if not files:
        pytest.skip("no AMBE+2 recordings in data/raw")
    raw = files[0]
    edu = base.edu_of(raw)
    freq, frames, csm, secret = base.post_decode.read_raw(str(raw))
    rows = base.load_edu_rows(str(edu)) if edu else None
    want8, want48 = base.render(frames, rows, 0, options(tmp_path), secret)
    reply = run(dict(raw=str(raw), edu=str(edu) if edu else "", key=0, options=options(tmp_path)))
    assert reply["error"] == "" and reply["error_after"] == ""
    assert reply["decoded"] == len(want48)
    assert reply["finished"] and reply["final_position"] == len(want48)
    seconds = len(want48) / 48000
    assert seconds * 0.8 <= reply["play_seconds"] <= seconds + 3, (reply["play_seconds"], seconds)


def test_pause_and_seek_move_the_position(tmp_path):
    files = [f for f in base.recordings(6) if f.stat().st_size > 52 + 36 * 60]
    if not files:
        pytest.skip("no recording long enough in data/raw")
    raw = files[0]
    edu = base.edu_of(raw)
    reply = run(dict(raw=str(raw), edu=str(edu) if edu else "", key=0, options=options(tmp_path), pause=True, seek=0.8))
    assert reply["paused_playing"] is False and reply["paused_position"] > 0
    assert abs(reply["seeked_position"] - 0.8 * reply["expected"]) <= 0.05 * reply["expected"]
    assert reply["finished"]
