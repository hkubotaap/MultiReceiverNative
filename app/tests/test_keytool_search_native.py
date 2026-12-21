# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_series.exe (keytool/series_search.cpp) against core.secret.onnx_cracker.SecretCracker.search_all_series(recording=True) and check_recording_key,
on the blocks of real recordings, clear and scrambled with known keys."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_series.exe", NATIVE / "build" / "keytool_series.exe") if p.is_file()), None)
DLL = APP.parent / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
MODELS = APP / "models" / "secret_voice"
pytestmark = pytest.mark.skipif(EXE is None or not DLL.is_file() or not MODELS.is_dir(), reason="keytool_series.exe, onnxruntime.dll or the secret models are missing")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

import post_decode  # noqa: E402
from core.analysis.recording_quality import load_rows  # noqa: E402
from core.crypto.pn_sequence import generate_pn_sequence_196  # noqa: E402
from core.crypto.secret_key import pack_secret_key  # noqa: E402
from core.crypto.secret_voice import THUMBDV_MAP  # noqa: E402
from core.secret.onnx_cracker import SecretCracker  # noqa: E402
from core.secret.recording_evidence import RecordingEvidence  # noqa: E402
from test_keytool_evidence_native import edu_of, recordings  # noqa: E402


def bit_text(array):
    return "".join("1" if v else "0" for v in np.asarray(array).reshape(-1))


def scramble(block, key):
    """the bits a radio would send for these clear bits under `key` (clear ^ PN in ThumbDV order)"""
    mask = np.asarray(generate_pn_sequence_196(key), dtype=np.uint8).reshape(4, 49)[:, THUMBDV_MAP].reshape(-1)
    return (np.asarray(block, dtype=np.uint8).reshape(-1, 196) ^ mask).reshape(-1, 49)


def blocks_of(path):
    freq, frames, csm, secret = post_decode.read_raw(str(path))
    edu = edu_of(path)
    rows, malformed = load_rows(str(edu)) if edu else ([], 0)
    evidence = RecordingEvidence(frames, rows, malformed)
    while not evidence.complete:
        evidence.scan(64)
    return evidence


def collect_cases():
    cases = []
    for path in recordings(40):
        evidence = blocks_of(path)
        for limit in (2, 8):
            blocks = evidence.blocks(limit)
            if blocks:
                cases.append(blocks)
    return cases


def test_search_results_follow_the_python():
    base = collect_cases()
    assert len(base) >= 6, "too few recordings with evidence blocks"
    keys = [12345, pack_secret_key(3, 777), pack_secret_key(10, 4321)]
    cases, expected = [], []
    cracker = SecretCracker(MODELS / "ambe2_ffnn.safetensors", MODELS / "ambe2_hybrid.safetensors")
    for n, blocks in enumerate(base[:14]):
        variants = [(blocks, None)] + [([scramble(b, key) for b in blocks], key) for key in keys[:2 if n % 2 else 3]]
        for variant, key in variants:
            for force in (False, True):
                check = key if key is not None else keys[0]
                cases.append(dict(blocks=[bit_text(b) for b in variant], force=force, check_key=check))
                found = cracker.search_all_series(variant, force=force, recording=True)
                result = cracker.last_series_result
                expected.append((found, result, cracker.check_recording_key([np.asarray(b) for b in variant], check)))
    request = dict(dll=str(DLL), model=str(MODELS / "ambe2_hybrid.onnx"), cases=cases)
    done = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=600)
    got = json.loads(done.stdout.decode("utf-8"))
    assert got["ok"], got
    hit = 0
    for row, (found, result, check) in zip(got["results"], expected):
        assert [e[0] for e in row["list"]] == [c[0] for c in found]
        for a, b in zip(row["list"], found):
            assert a[1] == pytest.approx(b[1], rel=1e-6, abs=1e-6) and a[2] == pytest.approx(b[2], rel=1e-4, abs=1e-3)
        assert row["result"]["accepted"] == bool(result["accepted"])
        assert row["result"]["key"] == result["key"]
        linear = result.get("linear")
        if linear:
            assert row["result"]["linear"]["candidate"] == linear["candidate"] and row["result"]["linear"]["candidate_series"] == linear["candidate_series"]
            assert row["result"]["linear"]["key"] == linear["key"] and row["result"]["linear"]["series"] == linear["series"]
            assert [(c[0], c[1]) for c in row["result"]["linear"]["candidates"]] == [(c["series"], c["key"]) for c in linear["candidates"]]
            assert row["result"]["linear"]["score"] == pytest.approx(linear["score"], rel=1e-6, abs=1e-6)
        assert row["check"]["accepted"] == bool(check["accepted"]) and row["check"]["key"] == check["key"]
        hit += bool(result["accepted"])
    assert hit >= 3, "no case found a key: the test would prove little"
