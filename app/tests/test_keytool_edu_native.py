# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_edu.exe (keytool/edu_summary.cpp) against core.analysis.recording_quality.parse_summary / gap_values on random edu files and on the real ones."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_edu.exe", NATIVE / "build" / "keytool_edu.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_edu.exe is not built")
sys.path.insert(0, str(APP))

from core.analysis.recording_quality import gap_values, parse_summary  # noqa: E402


def native(paths, gaps=()):
    done = subprocess.run([str(EXE)], input=json.dumps(dict(paths=[str(p) for p in paths], gaps=list(gaps))).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def random_row(rng):
    kind = rng.random()
    if kind < .05:
        return {"type": "header", "version": 1}
    if kind < .08:
        return rng.choice([[1, 2], 5, "text", None, True])   # not an object
    sacch = rng.choice([{}, None, 0, {"crcOK": True, "msgType": rng.choice([0, 1, 2, 10, True, 2.0, None]), "callStat": rng.choice([0, 1, 1, 2, None, True, 0.0]),
                                         "userCode": rng.choice([0, 5, 300, -1, 2.5, True, "x", None]), "makerCode": rng.choice([0, 101, 117, 5, None, 3.0])},
                        {"crcOK": False, "callStat": 1, "userCode": 9}, {"crcOK": 1, "msgType": 1, "callStat": 0, "userCode": 7, "makerCode": 8}])
    rich = rng.choice([{}, None, {"parityOK": True, "M": rng.choice([0, 1, 2, 3, 4, True, 3.0, None])}, {"parityOK": False, "M": 3}, {"parityOK": 1, "M": 2}])
    row = {"type": rng.choice(["frame", "frame", "frame", "event", None]), "F": rng.choice([1, 1, 1, 0, 2, True, None]), "sacch": sacch, "rich": rich}
    if rng.random() < .85:
        row["missed"] = rng.choice([0, 0, 0, 1, 3, 12, -1, 2.0, True, None, "1"])
    if rng.random() < .3:
        row["codec"] = rng.choice(["ralcwi", "ambe2", None])
    return row


def lines_of(rng):
    lines = []
    for _ in range(rng.randrange(0, 60)):
        row = random_row(rng)
        if rng.random() < .04:
            lines.append(rng.choice(["{broken", "", "   ", "\t", "nul", "[1", '{"a": 1}{"b": 2}']))
        else:
            lines.append(json.dumps(row, ensure_ascii=rng.random() < .5))
    return lines


@pytest.mark.parametrize("seed", range(60))
def test_random_edu_files_summarize_like_the_python(seed, tmp_path):
    rng = random.Random(seed)
    paths = []
    for i in range(6):
        lines = lines_of(rng)
        if rng.random() < .15:
            # a row whose sacch/rich is a truthy non-object makes the Python give up
            lines.append(json.dumps({"F": 1, "sacch": [1], "rich": {}}))
        ending = rng.choice(["\n", "\r\n", "\r"])
        data = ending.join(lines) + rng.choice(["", ending])
        raw = ("﻿" if rng.random() < .3 else "") + data
        path = tmp_path / f"{i}.jsonl"
        path.write_bytes(raw.encode("utf-8") + (b"\xff\xfe" if rng.random() < .05 else b""))
        paths.append(path)
    paths.append(tmp_path / "missing.jsonl")
    want = [parse_summary(str(p)) for p in paths]
    gaps = [(i, e) for i in range(len(paths)) for e in (None, 0, 10, 40)]
    reply = native(paths, gaps)
    assert reply["summaries"] == want
    assert [tuple(g) for g in reply["gaps"]] == [gap_values(want[i], e) for i, e in gaps]


def test_the_real_edu_files_summarize_like_the_python():
    root = APP.parent / "data" / "edu"
    files = sorted(root.glob("2026-12-1*/*.jsonl"))[:300]
    if not files:
        pytest.skip("no edu files in data/edu")
    want = [parse_summary(str(p)) for p in files]
    reply = native(files, [(i, None) for i in range(len(files))])
    assert reply["summaries"] == want
    assert [tuple(g) for g in reply["gaps"]] == [gap_values(w) for w in want]
    assert sum(w is not None for w in want) > 20
