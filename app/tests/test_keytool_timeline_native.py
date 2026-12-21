# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_timeline.exe (keytool/quality_timeline.cpp) against core.analysis.recording_quality.analyze_frames on real AMBE+2 recordings."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_timeline.exe", NATIVE / "build" / "keytool_timeline.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_timeline.exe is not built")
sys.path.insert(0, str(APP))

import post_decode  # noqa: E402
from core.analysis.recording_quality import analyze_frames, load_rows  # noqa: E402


def recordings(limit):
    found = []
    for path in sorted((APP.parent / "data" / "raw").glob("2026-12-1*/*.t98raw"), reverse=True):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or not 36 * 5 <= path.stat().st_size <= 52 + 36 * 400:
            continue
        head = path.read_bytes()[:64]
        if head[:8] == b"T98RAW03" and head[49] == 0:
            found.append(path)
        if len(found) >= limit * 3:
            break
    return found[::3][:limit]


def edu_of(raw):
    base = raw.stem
    path = raw.parents[2] / "edu" / f"{base[0:4]}-{base[4:6]}-{base[6:8]}" / (base + ".jsonl")
    return path if path.is_file() else None


def test_the_timeline_follows_the_python():
    files = recordings(40)
    assert files
    gapped = 0
    for raw in files:
        edu = edu_of(raw)
        _freq, frames, _csm, _secret = post_decode.read_raw(str(raw))
        rows, malformed = load_rows(str(edu)) if edu else ([], 0)
        want = analyze_frames(frames, rows, malformed)
        done = subprocess.run([str(EXE)], input=json.dumps(dict(raw=str(raw), edu=str(edu) if edu else "")).encode("utf-8"), capture_output=True, timeout=120)
        got = json.loads(done.stdout.decode("utf-8"))
        assert got["ok"], got
        assert got["aligned"] == want["aligned"], raw
        assert got["loss_pct"] == want["loss_pct"] or abs(got["loss_pct"] - want["loss_pct"]) < 1e-9, raw
        assert got["max_gap_ms"] == want["max_gap_ms"], raw
        if want["aligned"]:
            assert got["runs"] == [[a, b, s] for a, b, s in want["runs"]], raw
            assert got["duration_ms"] == want["duration_ms"], raw
            gapped += any(r[2] == "missing" for r in want["runs"])
    print("recordings", len(files), "with lost bursts", gapped)
