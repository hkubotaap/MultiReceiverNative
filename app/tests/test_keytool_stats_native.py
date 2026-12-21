# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_stats.exe (keytool/stats.cpp) against key_tool.compute_stats on the real recordings (each side starts from its own copy of stats_cache.json)."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
DATA = APP.parent / "data"
EXE = next((p for p in (NATIVE / "bin" / "keytool_stats.exe", NATIVE / "build" / "keytool_stats.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or not (DATA / "raw").is_dir(), reason="keytool_stats.exe or data/raw is missing")
sys.path.insert(0, str(APP))


def test_the_statistics_follow_the_python(tmp_path, monkeypatch):
    import key_tool
    original = DATA / "stats_cache.json"
    python_cache, native_cache = tmp_path / "py.json", tmp_path / "native.json"
    for target in (python_cache, native_cache):
        if original.is_file():
            shutil.copy(original, target)
    monkeypatch.setattr(key_tool, "STATS_CACHE_JSON", str(python_cache))
    monkeypatch.setattr(key_tool, "RX_LOG_CSV", str(tmp_path / "no_rx_log.csv"))
    want = key_tool.compute_stats()
    done = subprocess.run([str(EXE)], input=json.dumps(dict(data=str(DATA), cache=str(native_cache))).encode("utf-8"), capture_output=True, timeout=1800)
    got = json.loads(done.stdout.decode("utf-8"))
    assert got["ok"], got
    got = got["stats"]
    # the receiver may record while the Python (minutes) runs: compare what the Python saw
    cutoff = want["meta"]["span_end_ts"]
    assert [s for s in got["sessions"] if s[0] <= cutoff] == json.loads(json.dumps(want["sessions"]))
    assert [e for e in got["edu"] if e[0] <= cutoff] == json.loads(json.dumps(want["edu"]))
    assert got["meta"]["span_start_ts"] == want["meta"]["span_start_ts"] and got["meta"]["user_alias"] == want["meta"]["user_alias"]
    native_entries = json.loads(native_cache.read_text(encoding="utf-8"))
    python_entries = json.loads(python_cache.read_text(encoding="utf-8"))
    assert {k: v for k, v in native_entries.items() if k in python_entries} == python_entries
