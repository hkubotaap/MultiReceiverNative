# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Leftovers tidied at 受信開始, and IQ/measurement records in データ整理."""
import os
import time

from core.audio import data_cleanup as dc
from core.pipeline import housekeeping as hk

OLD = time.time() - 2 * 86400


def touch(path, data=b"x", mtime=OLD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


def test_trim_log_keeps_whole_last_lines_and_leaves_small_logs(tmp_path):
    log = tmp_path / "a.log"
    log.write_bytes(b"".join(b"line %06d\n" % i for i in range(1000)))   # 12 kB
    assert not hk.trim_log(log, max_bytes=20000, keep_bytes=1000)
    assert hk.trim_log(log, max_bytes=5000, keep_bytes=1000)
    lines = log.read_bytes().splitlines()
    assert lines[-1] == b"line 000999" and lines[0].startswith(b"line ") and len(lines) < 100
    assert len(log.read_bytes()) <= 1000


def test_clean_temp_removes_old_idle_files_and_stop_folders_only(tmp_path):
    old_idle = touch(tmp_path / "std-t98-iq-idle-123.cf32", b"")
    new_idle = touch(tmp_path / "std-t98-iq-idle-456.cf32", b"", mtime=time.time())
    stop = tmp_path / "std-t98-audio-stop-abc"
    stop.mkdir()
    os.utime(stop, (OLD, OLD))
    other = touch(tmp_path / "unrelated.cf32", b"")
    big = touch(tmp_path / "std-t98-audio-health.log", b"x\n" * (3 << 20))   # 6 MB
    removed, trimmed = hk.clean_temp(tmp_path)
    assert removed == 2 and trimmed == 1
    assert not old_idle.exists() and not stop.exists()
    assert new_idle.exists() and other.exists()                        # a running session / not ours
    assert big.stat().st_size <= hk.LOG_KEEP_BYTES


def test_clean_pending_recycles_only_old_call_folders(tmp_path, monkeypatch):
    recycled = []
    monkeypatch.setattr(hk, "_recycle", lambda paths: recycled.extend(paths) or True)
    old = touch(tmp_path / ".pending" / "20261009_old" / "a.t98raw").parent
    os.utime(old, (OLD, OLD))
    fresh = touch(tmp_path / ".pending" / "20261020_live" / "a.t98raw", mtime=time.time()).parent
    assert hk.clean_pending(tmp_path) == 1
    assert recycled == [str(old)] and fresh.exists()
    assert hk.clean_pending(tmp_path / "missing") == 0


def test_tidy_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(hk, "clean_temp", lambda: (_ for _ in ()).throw(OSError("boom")))
    result = hk.tidy(tmp_path)
    assert "temp_error" in result and result["pending"] == 0


def test_supervisor_starts_housekeeping_with_the_record_dir(tmp_path, monkeypatch):
    from core.pipeline import stack_supervisor as ss
    seen = []
    monkeypatch.setattr(hk, "tidy", lambda data_dir: seen.append(data_dir))
    supervisor = ss.StackSupervisor(repo_root=tmp_path, audio_args=("--audio-settings", "a.json",
                                                                    "--record-dir", str(tmp_path)))
    supervisor._start_housekeeping()
    for _ in range(100):
        if seen:
            break
        time.sleep(0.01)
    assert seen == [str(tmp_path)]


def test_iq_captures_and_gain_comparisons_are_a_cleanup_kind(tmp_path):
    touch(tmp_path / "iq_capture" / "20261011_181652.cf32", b"x" * 1000)
    touch(tmp_path / "iq_capture" / "20261011_181652.cf32.json", b"{}")
    touch(tmp_path / "iq_capture" / "20261012_235255.cf32", b"x" * 500)
    touch(tmp_path / "gain_compare" / "gain_compare_20261011_190458.csv", b"x" * 10)
    touch(tmp_path / "iq_capture" / "notes.txt", b"x")                  # no date: never a target
    inventory = dc.Inventory(dc.DataLayout(tmp_path))
    day = inventory.usage("iq", "2026-10-11")
    assert day.count == 2 and day.bytes == 1012                           # the .json is not a capture
    assert inventory.usage("iq", "2026-10-12").bytes == 500
    targets, skipped = dc.selection_paths(inventory, [("iq", "2026-10-11")])
    assert sorted(os.path.basename(path) for path, _, _ in targets) == [
        "20261011_181652.cf32", "20261011_181652.cf32.json", "gain_compare_20261011_190458.csv"]
    assert skipped == 0
    assert inventory.total_bytes() == 1512 + 0
    assert "iq" in dc.CleanupPolicy().cap_kinds
