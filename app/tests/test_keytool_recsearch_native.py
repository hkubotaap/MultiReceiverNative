# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_recsearch.exe (keytool/recording_search.cpp) against core.secret.recording_search.RecordingSearch on real secret recordings: the outcome (key, reason, sources,
candidates, metrics) with a fixed clock, with and without a registered key."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_recsearch.exe", NATIVE / "build" / "keytool_recsearch.exe") if p.is_file()), None)
DLL = APP.parent / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
MODELS = APP / "models" / "secret_voice"
pytestmark = pytest.mark.skipif(EXE is None or not DLL.is_file() or not MODELS.is_dir(), reason="keytool_recsearch.exe, onnxruntime.dll or the secret models are missing")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

import key_tool  # noqa: E402
import post_decode  # noqa: E402
from core.analysis.recording_quality import load_rows, parse_summary  # noqa: E402
from core.secret.onnx_cracker import SecretCracker  # noqa: E402
from core.secret.recording_evidence import RecordingEvidence  # noqa: E402
from core.secret.recording_search import RecordingSearch  # noqa: E402
from test_keytool_evidence_native import edu_of  # noqa: E402

RAW_ROOT = APP.parent / "data" / "raw"


def evidence_for(path):
    freq, frames, csm, secret = post_decode.read_raw(str(path))
    edu = edu_of(path)
    rows, malformed = load_rows(str(edu)) if edu else ([], 0)
    entry = RecordingEvidence(frames, rows, malformed, path=str(path))
    return entry, freq, secret


def secret_recordings(day="2026-12-12", freq_part="_351087500_"):
    out = []
    for path in sorted((RAW_ROOT / day).glob(f"*{freq_part}*.t98raw")):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or path.stat().st_size > 52 + 36 * 120:
            continue
        head = path.read_bytes()[:64]
        if head[:8] == b"T98RAW03" and head[49] == 0 and head[48] == 2:
            summary = parse_summary(str(edu_of(path))) if edu_of(path) else None
            if summary and isinstance(summary.get("uc"), int):
                out.append((path, summary))
    return out


def pool_for(target, candidates, limit=10):
    """the nearest recordings of the same frequency and user code (the audio service's nearness: by the time in the name)"""
    uc = dict(candidates)[target]["uc"]
    others = [p for p, s in candidates if p != target and s["uc"] == uc]
    others.sort(key=lambda p: abs(int(p.name[9:15]) - int(target.name[9:15])))
    return others[:limit]


def python_outcome(target, pool, preferred_key=0):
    cracker = SecretCracker(MODELS / "ambe2_ffnn.safetensors", MODELS / "ambe2_hybrid.safetensors")
    search = RecordingSearch(cracker, key_tool.verify_candidates, clock=lambda: 0.0)
    entry, freq, secret = evidence_for(target)
    sources = iter([evidence_for(p)[0] for p in pool])
    return search.run(entry, preferred_key=preferred_key, force=False, autoplay=True, manual_pool=False, user_code=entry.summary.get("uc") if entry.aligned else None,
                      pool_sources=lambda: sources)


def native_outcome(target, pool, preferred_key=0):
    entry, freq, secret = evidence_for(target)
    request = dict(dll=str(DLL), model=str(MODELS / "ambe2_hybrid.onnx"), target=dict(raw=str(target), edu=str(edu_of(target) or "")), pool=[dict(raw=str(p), edu=str(edu_of(p) or "")) for p in pool],
                   preferred_key=preferred_key, user_code=entry.summary.get("uc") if entry.aligned else -1)
    done = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=600)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def same_outcome(got, want):
    assert got["key"] == want.key and got["play"] == want.play and got["checked"] == want.checked
    assert got["reason"] == want.reason
    assert got["sources"] == list(want.sources)
    assert got["blocks"] == want.blocks
    assert [c[0] for c in got["candidates"]] == [c[0] for c in want.candidates]
    for a, b in zip(got["candidates"], want.candidates):
        assert a[1] == pytest.approx(b[1], rel=1e-6, abs=1e-6) and a[2] == pytest.approx(b[2], rel=1e-4, abs=1e-3)
        assert (a[3] is None) == (b[3] is None)
        if a[3] is not None:
            assert a[3] == pytest.approx(b[3], abs=1e-9)
    for name in ("scanned", "total", "good_bursts80", "longest_run80", "model_blocks"):
        assert got["metrics"][name] == want.metrics[name], name


@pytest.mark.parametrize("which", range(4))
def test_the_outcome_follows_the_python(which):
    candidates = secret_recordings()
    if len(candidates) < 8:
        pytest.skip("not enough short secret recordings of one channel in data/raw")
    target = candidates[which * 3 % len(candidates)][0]
    pool = pool_for(target, candidates)
    want = python_outcome(target, pool)
    got = native_outcome(target, pool)
    same_outcome(got, want)


def test_a_registered_key_is_checked_first():
    candidates = secret_recordings()
    cached = json.loads((APP.parent / "data" / "recording_keys.json").read_text(encoding="utf-8"))["records"]
    base = [(p, s) for p, s in candidates if os.path.normcase(os.path.relpath(p, APP.parent / "data")) in cached]
    if not base:
        pytest.skip("no short secret recording with a verified key")
    target = base[0][0]
    key = key_tool.parse_secret_key(cached[os.path.normcase(os.path.relpath(target, APP.parent / "data"))]["key"])
    pool = pool_for(target, candidates)
    want = python_outcome(target, pool, preferred_key=key)
    got = native_outcome(target, pool, preferred_key=key)
    same_outcome(got, want)
