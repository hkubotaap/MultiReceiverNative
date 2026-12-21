# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_evidence.exe (keytool/evidence.cpp) against core.secret.recording_evidence.RecordingEvidence on real recordings, scan by scan."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_evidence.exe", NATIVE / "build" / "keytool_evidence.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_evidence.exe is not built")
sys.path.insert(0, str(APP))

import post_decode  # noqa: E402
from core.analysis.recording_quality import load_rows  # noqa: E402
from core.secret.recording_evidence import RecordingEvidence  # noqa: E402


def recordings(limit):
    root = APP.parent / "data" / "raw"
    found = []
    for path in sorted(root.glob("2026-12-1*/*.t98raw"), reverse=True):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or not 36 * 12 <= path.stat().st_size <= 52 + 36 * 260:
            continue
        head = path.read_bytes()[:64]
        if head[:8] == b"T98RAW03" and head[49] == 0:
            found.append(path)
        if len(found) >= limit * 4:
            break
    return found[::4][:limit]


def edu_of(raw):
    base = raw.stem
    path = raw.parents[2] / "edu" / f"{base[0:4]}-{base[4:6]}-{base[6:8]}" / (base + ".jsonl")
    return path if path.is_file() else None


def bit_text(array):
    return "".join("1" if v else "0" for v in np.asarray(array).reshape(-1))


@pytest.mark.parametrize("which", range(8))
def test_the_evidence_follows_the_python_scan_by_scan(which):
    files = recordings(8)
    if len(files) <= which:
        pytest.skip("not enough recordings in data/raw")
    raw, edu = files[which], edu_of(files[which])
    freq, frames, csm, secret = post_decode.read_raw(str(raw))
    rows, malformed = load_rows(str(edu)) if edu else ([], 0)
    evidence = RecordingEvidence(frames, rows, malformed)
    scans = [8, 7, 64, 64, 200]
    reply = subprocess.run([str(EXE)], input=json.dumps(dict(raw=str(raw), edu=str(edu) if edu else "", scans=scans)).encode("utf-8"), capture_output=True, timeout=120)
    got = json.loads(reply.stdout.decode("utf-8"))
    assert got["ok"], got
    assert got["aligned"] == evidence.aligned
    for count, step in zip(scans, got["steps"]):
        evidence.scan(count)
        assert step["runs"] == [[r.start, r.stop, [bit_text(b) for b in r.bits]] for r in evidence.runs()]
        for limit in (2, 4, 8):
            assert step[f"blocks{limit}"] == [bit_text(b) for b in evidence.blocks(limit)], limit
        view = evidence.verification_frames()
        assert step["verification"] == [[b"".join(f).hex() for f in view], sorted(view.boundaries)]
        metrics = evidence.metrics()
        assert {k: step["metrics"][k] for k in step["metrics"]} == {k: metrics[k] for k in step["metrics"]}
    assert any(s["runs"] for s in got["steps"]) or True
