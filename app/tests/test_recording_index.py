# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツールの録音要約インデックス: 保存した要約が次回起動後も使われ、変わった録音だけ読み直す。"""
import json
import os
import struct

import key_tool as k
from recording_index import RecordingIndex

BASE = "20261012_101500_000001_ch28_351200000_abcdef012345"


def _write_raw(path, csm=b"CSM1", secret=2, frames=3):
    header = b"T98RAW03" + struct.pack("<q", 351200000) + b"\0" * 8 + struct.pack("<II", 4, 9)
    header += csm.ljust(16, b"\0") + bytes([secret]) + b"\0" * 3
    with open(path, "wb") as f:
        f.write(header + b"\0" * 36 * frames)


def _write_edu(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"type": "header"}) + "\n")
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _frame(crc=True, uc=274, mk=0):
    return {"type": "frame", "F": 1, "rich": {"F": 1, "parityOK": True, "M": 3},
            "sacch": {"crcOK": crc, "userCode": uc, "makerCode": mk}}


class Tool:
    _file_field = k.KeyTool._file_field
    _header_cached = k.KeyTool._header_cached
    _edu_summary = k.KeyTool._edu_summary
    _raw_stamp = k.KeyTool._raw_stamp
    _save_index = k.KeyTool._save_index

    def __init__(self, index_path, raw_dir, edu_dir):
        self._hdr_cache, self._sec_cache, self._size_seen, self._raw_mtime = {}, {}, {}, {}
        self._edu_cache, self._edu_path_cache = {}, {}
        self._index = RecordingIndex(str(index_path))
        sizes, mtimes = {}, {}
        files = k._list_files(str(raw_dir), ".t98raw", sizes, mtimes)
        self._size_seen.update(sizes)
        self._raw_mtime.update(mtimes)
        self._index.scan_edu(str(edu_dir), k._day_sub)
        self._raw_bases = {k._recording_base(p) for p in files}
        self.files = files


def _layout(tmp_path):
    raw_dir, edu_dir = tmp_path / "raw" / "2026-10-12", tmp_path / "edu" / "2026-10-12"
    raw_dir.mkdir(parents=True)
    edu_dir.mkdir(parents=True)
    raw, edu = raw_dir / (BASE + ".t98raw"), edu_dir / (BASE + ".jsonl")
    _write_raw(raw)
    _write_edu(edu, [_frame(), _frame(), _frame(crc=False)])
    return raw, edu, tmp_path / "index.json"


def test_saved_summaries_are_used_without_opening_the_files(tmp_path, monkeypatch):
    raw, edu, index_path = _layout(tmp_path)
    first = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    path = first.files[0]
    expected = {f: first._file_field(path, f) for f in ("freq", "csm", "secret", "user", "maker")}
    assert expected == {"freq": 351200000, "csm": "CSM1", "secret": True, "user": 274, "maker": 0}
    summary = first._edu_summary(path)
    assert summary["tot"] == 3 and summary["okc"] == 2 and abs(summary["crc_pct"] - 200 / 3) < 1e-12
    first._save_index()

    monkeypatch.setattr(k, "read_header_info", lambda p: (_ for _ in ()).throw(AssertionError("header read")))
    monkeypatch.setattr(k, "_parse_edu_summary", lambda p: (_ for _ in ()).throw(AssertionError("edu read")))
    second = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    assert {f: second._file_field(path, f) for f in expected} == expected
    assert second._edu_summary(path) == summary


def test_a_changed_recording_is_read_again(tmp_path):
    raw, edu, index_path = _layout(tmp_path)
    first = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    first._file_field(first.files[0], "user")
    first._save_index()
    # The recording was still being written: the header gets its secret flag later and the edu grows.
    _write_raw(raw, csm=b"CSM2", secret=1, frames=4)
    _write_edu(edu, [_frame(uc=99)] * 5)
    second = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    path = second.files[0]
    assert second._file_field(path, "csm") == "CSM2"
    assert second._file_field(path, "secret") is False
    assert second._file_field(path, "user") == 99
    assert second._edu_summary(path)["tot"] == 5


def test_deleted_recordings_are_dropped_and_a_broken_index_is_ignored(tmp_path):
    raw, edu, index_path = _layout(tmp_path)
    first = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    first._file_field(first.files[0], "user")
    first._save_index()
    assert BASE in json.loads(index_path.read_text(encoding="utf-8"))["records"]
    os.remove(raw)
    second = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    second._save_index()
    assert json.loads(index_path.read_text(encoding="utf-8"))["records"] == {}

    index_path.write_text("{not json", encoding="utf-8")
    _write_raw(raw)
    third = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    assert third._file_field(third.files[0], "csm") == "CSM1"


def test_edu_in_the_day_folder_wins_over_the_old_flat_layout(tmp_path):
    raw, edu, index_path = _layout(tmp_path)
    _write_edu(tmp_path / "edu" / (BASE + ".jsonl"), [_frame(uc=1)])           # old flat copy
    tool = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    assert tool._file_field(tool.files[0], "user") == 274
    os.remove(edu)
    tool = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    assert tool._file_field(tool.files[0], "user") == 1


def test_no_edu_means_no_summary(tmp_path):
    raw, edu, index_path = _layout(tmp_path)
    os.remove(edu)
    tool = Tool(index_path, tmp_path / "raw", tmp_path / "edu")
    assert tool._edu_summary(tool.files[0]) is None
    assert tool._file_field(tool.files[0], "user") is None


def test_a_key_saved_in_the_tool_is_seen_by_the_next_filter_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(k, "MANUAL_KEYS_CSV", str(tmp_path / "manual_keys.csv"))
    monkeypatch.setattr(k, "DATA_DIR", str(tmp_path))
    tool = type("T", (), {"_manual_keys": k.KeyTool._manual_keys})()
    tool._manual_keys_cache = (None, ({}, {}, {}))
    assert tool._manual_keys()[0] == {}
    k.set_key_binding("csm", "CSM1", 1234)       # within the 1 s re-check window
    assert tool._manual_keys()[0] == {"CSM1": 1234}
