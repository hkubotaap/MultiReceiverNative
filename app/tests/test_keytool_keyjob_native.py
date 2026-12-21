# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's KeyJob (keytool/key_job.cpp) on a copy of the real data: a secret recording without a registered or cached key finds its key, and the verified key is remembered in recording_keys.json."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_keyjob.exe", NATIVE / "build" / "keytool_keyjob.exe") if p.is_file()), None)
DLL = APP.parent / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
pytestmark = pytest.mark.skipif(EXE is None or not DLL.is_file(), reason="keytool_keyjob.exe or onnxruntime.dll is missing")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

from core.secret.recording_keys import ReferenceRecordingKeyCache  # noqa: E402
from test_keytool_recsearch_native import RAW_ROOT, edu_of, pool_for, secret_recordings  # noqa: E402
from test_keytool_evidence_native import edu_of as edu_path_of  # noqa: E402


def test_a_secret_recording_finds_its_key_and_remembers_it(tmp_path):
    candidates = secret_recordings()
    if len(candidates) < 8:
        pytest.skip("not enough secret recordings in data/raw")
    target = candidates[3][0]
    pool = pool_for(target, candidates, limit=30)
    data = tmp_path / "data"
    for path in [target, *pool]:
        for source in (path, edu_path_of(path)):
            if source is None:
                continue
            relative = source.relative_to(APP.parent / "data")
            (data / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, data / relative)
    copy = data / target.relative_to(APP.parent / "data")
    done = subprocess.run([str(EXE)], input=json.dumps(dict(data=str(data), app=str(APP), path=str(copy))).encode("utf-8"), capture_output=True, timeout=300)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"] and reply["finished"] and reply["error"] == "", reply
    cached = json.loads((APP.parent / "data" / "recording_keys.json").read_text(encoding="utf-8"))["records"]
    assert reply["key"] is not None and reply["key"] > 0, reply["message"]
    assert reply["remembered"] is True
    records = json.loads((data / "recording_keys.json").read_text(encoding="utf-8"))["records"]
    assert len(records) == 1
    row = next(iter(records.values()))
    assert row["frequency"] == 351087500 and row["context"]["analysis"] == 2
    # the same recording looked up by the Python cache with the same context finds the key
    stamp = [copy.stat().st_size, copy.stat().st_mtime_ns]
    key = ReferenceRecordingKeyCache(data / "recording_keys.json").lookup(str(copy), row["frequency"], row["uc"], tuple(stamp), context=row["context"], metadata_path=str(edu_path_of(copy)) if edu_path_of(copy) else None)
    assert key == reply["key"]
