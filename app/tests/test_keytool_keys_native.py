# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_keys.exe (keytool/key_cache.cpp) against core.secret.recording_keys.RecordingKeyCache on the real recording_keys.json and on changed queries."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_keys.exe", NATIVE / "build" / "keytool_keys.exe") if p.is_file()), None)
CACHE = APP.parent / "data" / "recording_keys.json"
pytestmark = pytest.mark.skipif(EXE is None or not CACHE.is_file(), reason="keytool_keys.exe or data/recording_keys.json is missing")
sys.path.insert(0, str(APP))

from core.secret.recording_keys import ReferenceRecordingKeyCache  # noqa: E402


def native(cache, queries):
    done = subprocess.run([str(EXE)], input=json.dumps(dict(cache=str(cache), queries=queries), ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def edu_of(raw):
    base = Path(raw).stem
    day = f"{base[0:4]}-{base[4:6]}-{base[6:8]}"
    path = Path(raw).parents[2] / "edu" / day / (base + ".jsonl")
    return str(path) if path.is_file() else ""


def stamp_of(path):
    st = os.stat(path)
    return [st.st_size, st.st_mtime_ns]


def test_the_real_cache_hits_and_misses_like_the_python():
    data = json.loads(CACHE.read_text(encoding="utf-8"))
    rng = random.Random(4)
    queries, cases = [], []
    for identity, row in list(data["records"].items()):
        raw = (CACHE.parent / identity).resolve()
        if not raw.is_file():
            continue
        metadata = edu_of(raw)
        context = row.get("context")
        variants = [(row["frequency"], row["uc"], stamp_of(raw), context), (row["frequency"] + 1, row["uc"], stamp_of(raw), context), (row["frequency"], None if row["uc"] is not None else 5, stamp_of(raw), context),
                    (row["frequency"], row["uc"], [row["stamp"][0] + 1, row["stamp"][1]], context), (row["frequency"], row["uc"], stamp_of(raw), None),
                    (row["frequency"], row["uc"], stamp_of(raw), dict(context or {}, binding=12345))]
        for frequency, uc, stamp, ctx in variants:
            queries.append(dict(recording=str(raw), frequency=frequency, uc=uc, stamp=stamp, context=ctx, metadata=metadata))
            cases.append((str(raw), frequency, uc, stamp, ctx, metadata))
        if len(cases) > 1500:
            break
    assert len(cases) > 100, "the cache has too few recordings that still exist"
    reference = ReferenceRecordingKeyCache(CACHE)
    want = [reference.lookup(r, f, u, tuple(s), context=c, metadata_path=m or None) for r, f, u, s, c, m in cases]
    got = native(CACHE, queries)
    assert got["keys"] == want
    assert sum(1 for k in want if k) > 20, "no query hit: the test would prove nothing"
    assert [i for i in got["identities"][:50]] == [reference._identity(c[0]) for c in cases[:50]]
