# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_render.exe (keytool/offline_render.cpp) against core.audio.offline_render.render on real recordings: the 8 kHz and 48 kHz PCM must be identical."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_render.exe", NATIVE / "build" / "keytool_render.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_render.exe is not built")
sys.path.insert(0, str(APP))

from core.audio.offline_render import load_edu_rows, max_frames, render  # noqa: E402
from core.audio.recordings import AudioSettings  # noqa: E402
import post_decode  # noqa: E402


def recordings(count):
    """AMBE+2 recordings of the real data, short ones first (they keep the test quick), with and without an edu file."""
    root = APP.parent / "data" / "raw"
    found = []
    for path in sorted(root.glob("2026-12-1*/*.t98raw")):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or not 36 * 20 <= path.stat().st_size <= 52 + 36 * 400:
            continue
        data = path.read_bytes()[:64]
        if data[:8] == b"T98RAW03" and data[49] == 0:
            found.append(path)
        if len(found) >= count * 3:
            break
    return found[::3][:count] if len(found) >= count * 3 else found[:count]


def edu_of(raw):
    base = raw.stem
    day = f"{base[0:4]}-{base[4:6]}-{base[6:8]}"
    path = raw.parents[2] / "edu" / day / (base + ".jsonl")
    return path if path.is_file() else None


def run(raw, edu, key, options, tmp_path, secret_header=True):
    request = dict(raw=str(raw), edu=str(edu) if edu else None, key=key, options=options, secret_header=secret_header, out8=str(tmp_path / "o8.pcm"), out48=str(tmp_path / "o48.pcm"))
    done = subprocess.run([str(EXE)], input=json.dumps(request, default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o)).encode("utf-8"), capture_output=True, timeout=300)
    reply = json.loads(done.stdout.decode("utf-8"))
    return reply, np.fromfile(tmp_path / "o8.pcm", dtype="<i2"), np.fromfile(tmp_path / "o48.pcm", dtype="<i2")


OPTION_SETS = [{}, {"hq_resampler": False}, {"fill_lost_frames": False}, {"flywheel_recovery": False}, {"soft_voice_fec": False, "pitch_plc": False}, {"ambe_high_band_shelf": False, "speaker_agc": False}]


@pytest.mark.parametrize("which", range(4))
def test_a_recording_renders_like_the_python(which, tmp_path):
    files = recordings(4)
    if len(files) <= which:
        pytest.skip("not enough AMBE+2 recordings in data/raw")
    raw = files[which]
    edu = edu_of(raw)
    freq, frames, csm, secret = post_decode.read_raw(str(raw))
    rows = load_edu_rows(str(edu)) if edu else None
    base = dict(AudioSettings(str(tmp_path / "none.json"), None).values)
    for extra in OPTION_SETS:
        options = {**base, **extra}
        for key in (0, 12345):
            want8, want48 = render(frames, rows, key, options, secret)
            reply, got8, got48 = run(raw, edu, key, options, tmp_path)
            assert reply["ok"], reply
            assert reply["frames"] == len(frames) and reply["max_frames"] == max_frames(frames, rows)
            assert len(got8) == len(want8) and len(got48) == len(want48), (extra, key, len(got8), len(want8), len(got48), len(want48))
            assert np.array_equal(got8, want8), (extra, key, int(np.abs(got8.astype(int) - want8).max()))
            assert np.array_equal(got48, want48), (extra, key, int(np.abs(got48.astype(int) - want48).max()))
    assert np.any(want8)
