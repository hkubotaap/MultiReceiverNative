# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_render.exe on RALCWI recordings (the neural vocoder v6 through onnxruntime) against core.audio.offline_render.render (the PyTorch worker)."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
import test_keytool_render_native as base  # noqa: E402

EXE = base.EXE
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_render.exe is not built")
sys.path.insert(0, str(APP))

from core.analysis.ralcwi_recording import read_frames  # noqa: E402
from core.audio.neural_ralcwi import library_options  # noqa: E402
from core.audio.offline_render import load_edu_rows, render  # noqa: E402


def ralcwi_recordings(limit):
    out = []
    for path in sorted((APP.parent / "data" / "raw").glob("2026-12-1*/*_ralcwi.t98raw"), reverse=True):
        head = path.read_bytes()[:64]
        if head[:8] == b"T98RAW03" and head[49] == 1 and head[48] != 2 and 36 * 15 <= path.stat().st_size - 52 <= 36 * 200:
            out.append(path)
        if len(out) >= limit:
            break
    return out


def run_native(raw, edu, options, tmp_path):
    request = dict(raw=str(raw), edu=str(edu) if edu else None, key=0, options=options, repo=str(APP.parent), out8=str(tmp_path / "o8.pcm"), out48=str(tmp_path / "o48.pcm"))
    done = subprocess.run([str(EXE)], input=json.dumps(request, default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o)).encode("utf-8"), capture_output=True, timeout=600)
    reply = json.loads(done.stdout.decode("utf-8"))
    return reply, np.fromfile(tmp_path / "o8.pcm", dtype="<i2"), np.fromfile(tmp_path / "o48.pcm", dtype="<i2")


@pytest.mark.parametrize("which", range(3))
def test_a_ralcwi_recording_renders_like_the_python(which, tmp_path, monkeypatch):
    files = ralcwi_recordings(3)
    if len(files) <= which:
        pytest.skip("no plain RALCWI recording in data/raw")
    raw = files[which]
    edu = base.edu_of(raw)
    frames = read_frames(str(raw))
    rows = load_edu_rows(str(edu)) if edu else None
    monkeypatch.setenv("DCR_RALCWI_AI_LIVE", "1")   # tests/conftest.py turns the real neural worker off; this test opts in
    options = library_options(dict(base.AudioSettings(str(tmp_path / "none.json"), None).values, speaker_agc=False, listen_preserve_audio=True))
    try:
        want8, want48 = render(frames, rows, 0, options, None)
    except Exception as exc:   # the PyTorch reference needs its own environment
        pytest.skip(f"the Python RALCWI reference is not available here: {exc}")
    reply, got8, got48 = run_native(raw, edu, options, tmp_path)
    assert reply["ok"], reply
    assert len(got8) == len(want8) and len(got48) == len(want48), (len(got8), len(want8), len(got48), len(want48))
    assert np.any(want8), "the reference is silent"
    worst8 = int(np.abs(got8.astype(int) - want8.astype(int)).max())
    worst48 = int(np.abs(got48.astype(int) - want48.astype(int)).max())
    assert worst8 <= 1 and worst48 <= 4, (worst8, worst48)
