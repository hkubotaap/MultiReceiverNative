# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
# Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
#   connection of the model to the receiver (live playback).
# Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""audio_tokuder_live.exe (native_ui/audio/tokuder_live.cpp on t99_core and tokuder_core) against core.audio.tokuder_live.LiveTokuder with the C worker.

The frames are the ARIB 4.1-E1 test signal (test_t99.py): a voice call with its four SACCH words, lost frames, an end of call, a second call and a
silence. What each channel heard must be the same samples, the status texts and the call's identity the same text."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
NATIVE = ROOT / "native_ui"
CANDIDATES = [Path(os.environ["T98_TOKUDER_LIVE_EXE"])] if os.environ.get("T98_TOKUDER_LIVE_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_tokuder_live.exe", NATIVE / "build" / "audio_tokuder_live.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or not (ROOT / "vocoders" / "tokuder" / "tokuder48_causal_v1.tkw").is_file(),
                                reason="audio_tokuder_live.exe or the TOKUDER weights are missing")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

from test_t99 import END, SACCH, TC1, TC2, air_frame  # noqa: E402


def frame_hex(bits):
    return int("".join(map(str, bits)), 2).to_bytes(48, "big").hex()


def voice(index):
    return frame_hex(air_frame("D5DF" + SACCH[index % 4] + TC1 + TC2))


def step(now, hex_text, channel=2, **quality):
    return dict(now=now, channel=channel, quality=dict(frame_dw_hex=hex_text, **quality))


def scenario():
    steps, now = [], 100.0
    for i in range(6):                                   # a call
        steps.append(step(now, voice(i)))
        now += 0.08
    steps.append(step(now, voice(6), missed=2))          # two lost RF frames are filled
    now += 0.3
    steps.append(step(now, voice(7), missed=40))         # too many lost: a new interval
    now += 0.08
    steps.append(step(now, "zz" * 48))                   # no usable frame
    now += 0.08
    steps.append(step(now, voice(8)))
    now += 0.08
    steps.append(step(now, frame_hex(air_frame(END))))   # end of call: the tail is kept
    now += 0.5
    steps.append(dict(sleep=0.3))
    for i in range(4):                                   # a second call on the same channel, and another channel at the same time
        steps.append(step(now, voice(i)))
        steps.append(step(now + 0.01, voice(i + 1), channel=5))
        now += 0.08
    steps.append(dict(sleep=0.2))
    steps.append(dict(idle=now + 1.0))                   # silence of 1 s: the intervals are flushed
    steps.append(dict(idle=now + 3.0))
    steps.append(step(now + 5.0, voice(0)))              # a new call after the gap
    return steps


def test_live_tokuder_matches_the_python(tmp_path):
    steps_file, reference = tmp_path / "steps.json", tmp_path / "reference.json"
    steps_file.write_text(json.dumps(dict(steps=scenario())))
    done = subprocess.run([str(ROOT / "python" / "python.exe"), "-I", str(APP / "tools" / "tokuder_live_reference.py"), str(steps_file), str(reference)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert done.returncode == 0, done.stderr
    done = subprocess.run([str(EXE), str(ROOT)], input=steps_file.read_text(), capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    want, got = json.loads(reference.read_text(encoding="utf-8")), json.loads(done.stdout)
    assert [s.get("status") for s in got["out"]] == [s.get("status") for s in want["out"]]
    assert [s.get("call_quality") for s in got["out"]] == [s.get("call_quality") for s in want["out"]]
    assert sorted(got["pcm"]) == sorted(want["pcm"]) == ["2", "5"]
    for channel in want["pcm"]:
        a, b = np.array(got["pcm"][channel], np.int32), np.array(want["pcm"][channel], np.int32)
        assert len(a) == len(b) > 1000
        assert np.abs(a - b).max() <= 1, channel
    assert any("127-0123456" in (s.get("status") or "") for s in got["out"])
