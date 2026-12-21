# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_housekeeping.exe (controller/housekeeping.cpp) against core.pipeline.housekeeping on the same trees."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_housekeeping.exe", NATIVE / "build" / "controller_housekeeping.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_housekeeping.exe is not built")
sys.path.insert(0, str(APP))

from core.pipeline import housekeeping as hk  # noqa: E402

OLD = time.time() - 2 * 86400


def native(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def touch(path, data=b"x", mtime=OLD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


def test_trim_log_matches(tmp_path):
    for count, max_bytes, keep in ((1000, 20000, 1000), (1000, 5000, 1000), (50, 100, 7), (3, 5, 1000)):
        text = b"".join(b"line %06d\n" % i for i in range(count))
        python_log, native_log = tmp_path / "py.log", tmp_path / "nat.log"
        python_log.write_bytes(text)
        native_log.write_bytes(text)
        want = hk.trim_log(python_log, max_bytes=max_bytes, keep_bytes=keep)
        got = native(dict(op="trim", path=str(native_log), max_bytes=max_bytes, keep_bytes=keep))["trimmed"]
        assert got == want, (count, max_bytes, keep)
        assert native_log.read_bytes() == python_log.read_bytes()
    assert native(dict(op="trim", path=str(tmp_path / "missing.log"), max_bytes=1, keep_bytes=1))["trimmed"] is False


def build_temp(root):
    touch(root / "std-t98-iq-idle-123.cf32", b"")
    touch(root / "std-t98-iq-idle-456.cf32", b"", mtime=time.time())
    touch(root / "std-t98-iq-idle-789.txt", b"")
    stop = root / "std-t98-audio-stop-abc"
    stop.mkdir()
    (stop / "stop").write_bytes(b"")
    os.utime(stop, (OLD, OLD))
    fresh = root / "std-t98-audio-stop-new"
    fresh.mkdir()
    touch(root / "unrelated.cf32", b"")
    touch(root / "std-t98-audio-health.log", b"x\n" * (3 << 20))
    touch(root / "std-t98-gui.log", b"x\n" * 100)


def listing(root):
    return sorted((str(p.relative_to(root)), p.stat().st_size if p.is_file() else -1) for p in root.rglob("*"))


def test_clean_temp_matches(tmp_path):
    python_dir, native_dir = tmp_path / "py", tmp_path / "nat"
    python_dir.mkdir(); native_dir.mkdir()
    build_temp(python_dir)
    build_temp(native_dir)
    now = time.time()
    removed, trimmed = hk.clean_temp(python_dir, now=now)
    got = native(dict(op="temp", dir=str(native_dir), now=now))
    assert (got["removed"], got["trimmed"]) == (removed, trimmed)
    assert listing(native_dir) == listing(python_dir)


def test_clean_pending_matches(tmp_path, monkeypatch):
    recycled = []
    monkeypatch.setattr(hk, "_recycle", lambda paths: recycled.extend(str(p) for p in paths) or True)
    old = touch(tmp_path / ".pending" / "20261009_old" / "a.t98raw").parent
    os.utime(old, (OLD, OLD))
    touch(tmp_path / ".pending" / "20261020_live" / "a.t98raw", mtime=time.time())
    mixed = touch(tmp_path / ".pending" / "20261011_mixed" / "a.t98raw", mtime=OLD).parent   # old folder, but a newer file inside
    touch(mixed / "b.t98raw", mtime=time.time())
    os.utime(mixed, (OLD, OLD))
    (tmp_path / ".pending" / "loose.txt").write_text("not a folder")
    now = time.time()
    want = hk.clean_pending(tmp_path, now=now)
    got = native(dict(op="pending", data_dir=str(tmp_path), now=now, max_age=hk.PENDING_MAX_AGE))
    assert got["count"] == want
    assert sorted(Path(p).name for p in got["recycled"]) == sorted(Path(p).name for p in recycled) == ["20261009_old"]
    assert native(dict(op="pending", data_dir=str(tmp_path / "missing"), now=now, max_age=hk.PENDING_MAX_AGE))["count"] == 0
