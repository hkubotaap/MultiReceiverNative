# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_speech.exe (keytool/speech.cpp) against key_tool.speech_likeness on real recordings: the verification frames and the whole recording, with several keys."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_speech.exe", NATIVE / "build" / "keytool_speech.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_speech.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

import key_tool  # noqa: E402
from core.crypto.secret_key import pack_secret_key  # noqa: E402
from test_keytool_evidence_native import edu_of, recordings  # noqa: E402
from test_keytool_search_native import blocks_of  # noqa: E402

KEYS = [0, 12345, 9999, pack_secret_key(3, 777), pack_secret_key(15, 32767), 1]


@pytest.mark.parametrize("which", range(6))
def test_speech_likeness_follows_the_python(which):
    files = recordings(6)
    if len(files) <= which:
        pytest.skip("not enough recordings in data/raw")
    raw = files[which]
    edu = edu_of(raw)
    evidence = blocks_of(raw)
    verification = evidence.verification_frames()
    reply = subprocess.run([str(EXE)], input=json.dumps(dict(raw=str(raw), edu=str(edu) if edu else "", keys=KEYS)).encode("utf-8"), capture_output=True, timeout=300)
    got = json.loads(reply.stdout.decode("utf-8"))
    assert got["ok"], got
    assert got["verification_frames"] == len(verification)
    seen_pairs = 0
    for key, row in zip(KEYS, got["keys"]):
        want_v = key_tool.speech_likeness(verification, key)
        want_w = key_tool.speech_likeness(list(evidence.frames), key)
        assert row["verification"][1] == want_v[1] and row["verification"][0] == pytest.approx(want_v[0], abs=1e-12), (key, row, want_v)
        assert row["whole"][1] == want_w[1] and row["whole"][0] == pytest.approx(want_w[0], abs=1e-12), (key, row, want_w)
        seen_pairs += want_w[1]
    assert seen_pairs > 0
