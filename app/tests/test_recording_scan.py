# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""録音フォルダの差分走査(recording_scan.py)と、それを使う索引・一覧の部分更新。"""
import os
import struct
import time

import pytest

import key_tool as k
from recording_index import RecordingIndex
from recording_scan import DirScanCache, files_in_dir, folder_for_day, is_day_folder

HOUR = 3600
NOW = lambda: time.time_ns()  # noqa: E731


def make(root, rel, content=b"x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return str(path)


def age(path, seconds):
    """フォルダ(ファイル)の更新時刻を seconds 秒前にする(落ち着いたフォルダを作る)。"""
    old = time.time() - seconds
    os.utime(path, (old, old))


def paths(entries):
    return sorted(p for p, _s, _m in entries)


def test_day_folder_names():
    assert is_day_folder("2026-11-13") and not is_day_folder("2026-11-1") and not is_day_folder("20261113")
    assert not is_day_folder("abcd-ef-gh") and folder_for_day("20261113") == "2026-11-13"


def test_the_tree_scan_lists_what_the_plain_listing_listed(tmp_path):
    """日付フォルダ・旧フラット配置・日付名でないフォルダ・その下のフォルダまで、k._list_files と同じ。"""
    make(tmp_path, "2026-11-12/20261112_000001_a.t98raw")
    make(tmp_path, "2026-11-13/20261113_000001_b.t98raw")
    make(tmp_path, "2026-11-13/20261113_000002_c.t98rawx")             # 別の拡張子
    make(tmp_path, "20251001_000001_old.t98raw")                          # 旧フラット配置
    make(tmp_path, "misc/20260101_000001_m.t98raw")                       # 日付名でないフォルダ
    make(tmp_path, "misc/deep/20260101_000002_n.t98raw")
    make(tmp_path, "2026-11-14/inner/20261114_000001_z.t98raw")           # 日付フォルダの中のフォルダ
    make(tmp_path, "2026-11-14/20261114_000002_y.t98raw")
    sizes, mtimes = {}, {}
    expected = k._list_files(str(tmp_path), ".t98raw", sizes, mtimes)
    got = DirScanCache().scan_tree(str(tmp_path), ".t98raw")
    assert paths(got) == sorted(expected)
    assert {p: (s, m) for p, s, m in got} == {p: (sizes[p], mtimes[p]) for p in expected}


def test_only_the_asked_day_folders_are_read_but_flat_files_always(tmp_path):
    make(tmp_path, "2026-11-12/20261112_000001_a.t98raw")
    make(tmp_path, "2026-11-13/20261113_000001_b.t98raw")
    make(tmp_path, "20251001_000001_old.t98raw")
    make(tmp_path, "misc/20260101_000001_m.t98raw")
    cache = DirScanCache()
    got = cache.scan_tree(str(tmp_path), ".t98raw", {"2026-11-13"})
    assert sorted(os.path.basename(p) for p in paths(got)) == [
        "20251001_000001_old.t98raw", "20260101_000001_m.t98raw", "20261113_000001_b.t98raw"]
    assert cache.scanned == 1                                  # 2026-11-12 は開いていない


def test_a_missing_root_is_empty(tmp_path):
    assert DirScanCache().scan_tree(str(tmp_path / "none"), ".t98raw") == []
    assert files_in_dir(str(tmp_path / "none"), ".jsonl") == []


def test_a_settled_folder_is_not_read_again(tmp_path):
    make(tmp_path, "2026-11-01/20261101_000001_a.t98raw")
    make(tmp_path, "2026-11-01/20261101_000002_b.t98raw")
    age(tmp_path / "2026-11-01", 3 * HOUR)
    cache = DirScanCache()
    first = cache.scan_tree(str(tmp_path), ".t98raw")
    second = cache.scan_tree(str(tmp_path), ".t98raw")
    assert paths(first) == paths(second) and len(first) == 2
    assert (cache.scanned, cache.reused) == (1, 1)


def test_a_recent_folder_is_read_every_time(tmp_path):
    """録音中の raw は伸びるだけでフォルダの更新時刻は変わらない: 新しいフォルダは使い回さない。"""
    path = make(tmp_path, "2026-11-13/20261113_120000_a.t98raw", b"x" * 10)
    cache = DirScanCache()
    assert cache.scan_tree(str(tmp_path), ".t98raw")[0][1] == 10
    with open(path, "ab") as f:
        f.write(b"y" * 90)                                    # 同じファイルが伸びる
    assert cache.scan_tree(str(tmp_path), ".t98raw")[0][1] == 100
    assert cache.reused == 0 and cache.scanned == 2


def test_added_and_removed_files_are_seen_in_a_settled_folder(tmp_path):
    a = make(tmp_path, "2026-11-01/20261101_000001_a.t98raw")
    folder = tmp_path / "2026-11-01"
    age(folder, 3 * HOUR)
    cache = DirScanCache()
    assert paths(cache.scan_tree(str(tmp_path), ".t98raw")) == [a]
    b = make(tmp_path, "2026-11-01/20261101_000002_b.t98raw")      # フォルダの更新時刻が今になる
    assert paths(cache.scan_tree(str(tmp_path), ".t98raw")) == sorted([a, b])
    age(folder, 3 * HOUR)                                           # また落ち着く
    assert paths(cache.scan_tree(str(tmp_path), ".t98raw")) == sorted([a, b])
    assert cache.reused == 0
    cache.scan_tree(str(tmp_path), ".t98raw")
    assert cache.reused == 1
    os.remove(a)
    assert paths(cache.scan_tree(str(tmp_path), ".t98raw")) == [b]


def test_a_folder_dated_in_the_future_is_never_reused(tmp_path):
    make(tmp_path, "2026-11-01/20261101_000001_a.t98raw")
    age(tmp_path / "2026-11-01", -5 * HOUR)                         # 時計のずれ
    cache = DirScanCache()
    cache.scan_tree(str(tmp_path), ".t98raw")
    cache.scan_tree(str(tmp_path), ".t98raw")
    assert cache.reused == 0


def test_a_day_folder_with_a_subfolder_is_not_cached(tmp_path):
    inner = make(tmp_path, "2026-11-01/inner/20261101_000001_z.t98raw")
    top = make(tmp_path, "2026-11-01/20261101_000002_y.t98raw")
    age(tmp_path / "2026-11-01", 3 * HOUR)
    cache = DirScanCache()
    assert paths(cache.scan_tree(str(tmp_path), ".t98raw")) == sorted([inner, top])
    make(tmp_path, "2026-11-01/inner/20261101_000003_w.t98raw")      # 親の更新時刻に出ない増減
    age(tmp_path / "2026-11-01", 3 * HOUR)
    assert len(cache.scan_tree(str(tmp_path), ".t98raw")) == 3
    assert cache.reused == 0


def test_the_cache_can_be_switched_off_and_forgotten(tmp_path):
    make(tmp_path, "2026-11-01/20261101_000001_a.t98raw")
    age(tmp_path / "2026-11-01", 3 * HOUR)
    off = DirScanCache(settle_ns=float("inf"))
    off.scan_tree(str(tmp_path), ".t98raw")
    off.scan_tree(str(tmp_path), ".t98raw")
    assert off.reused == 0
    cache = DirScanCache()
    cache.scan_tree(str(tmp_path), ".t98raw")
    cache.forget()
    cache.scan_tree(str(tmp_path), ".t98raw")
    assert (cache.scanned, cache.reused) == (2, 0)


# ---------------------------------------------------------------------------
# RecordingIndex: edu の部分列挙と、全日分の在庫を壊さない raw の入れ替え


def day_sub(base):
    return k._day_sub(base)


def edu(root, name, content=b"{}\n"):
    return make(root, name, content)


def test_a_partial_edu_scan_keeps_the_other_days_and_looks_up_unscanned_ones(tmp_path):
    e12 = edu(tmp_path, "2026-11-12/20261112_000001_a.jsonl")
    e13 = edu(tmp_path, "2026-11-13/20261113_000001_b.jsonl")
    flat = edu(tmp_path, "20251001_000001_old.jsonl")
    index = RecordingIndex(str(tmp_path / "index.json"))
    index.scan_edu(str(tmp_path), day_sub, {"2026-11-13"})
    assert index.edu_scanned
    assert index.edu_file("20261113_000001_b")[0] == e13
    # 列挙していない日は、その場で直接調べる(「edu なし」にしない)。
    assert index.edu_file("20261112_000001_a")[0] == e12
    assert index.edu_file("20261112_999999_none") is None
    assert index.edu_file("20251001_000001_old")[0] == flat
    # あとから全日分を列挙すると、無い日は「edu なし」で確定する。
    index.scan_edu(str(tmp_path), day_sub)
    assert index.edu_file("20261112_000001_a")[0] == e12
    assert index.edu_file("20261112_999999_none") is None


def test_a_partial_edu_scan_replaces_only_its_own_days(tmp_path):
    edu(tmp_path, "2026-11-12/20261112_000001_a.jsonl")
    edu(tmp_path, "2026-11-13/20261113_000001_b.jsonl")
    index = RecordingIndex(str(tmp_path / "index.json"))
    index.scan_edu(str(tmp_path), day_sub)
    os.remove(tmp_path / "2026-11-13" / "20261113_000001_b.jsonl")
    c = edu(tmp_path, "2026-11-13/20261113_000009_c.jsonl")
    index.scan_edu(str(tmp_path), day_sub, {"2026-11-13"})
    assert index.edu_file("20261113_000001_b") is None
    assert index.edu_file("20261113_000009_c")[0] == c
    assert index.edu_file("20261112_000001_a") is not None          # 触っていない日は前回のまま


def test_the_day_folder_still_wins_over_the_flat_layout_with_a_partial_scan(tmp_path):
    inside = edu(tmp_path, "2026-11-13/20261113_000001_a.jsonl")
    edu(tmp_path, "20261113_000001_a.jsonl")
    index = RecordingIndex(str(tmp_path / "index.json"))
    index.scan_edu(str(tmp_path), day_sub, {"2026-11-13"})
    assert index.edu_file("20261113_000001_a")[0] == inside


def test_an_edu_scan_through_the_cache_matches_the_plain_scan(tmp_path):
    for name in ("2026-11-01/20261101_000001_a.jsonl", "2026-11-01/20261101_000002_b.jsonl",
                 "2026-11-02/20261102_000001_c.jsonl", "2026-11-02/20261101_000009_wrong_day.jsonl",
                 "misc/20261101_000001_x.jsonl", "20251001_000001_old.jsonl"):
        edu(tmp_path, name)
    age(tmp_path / "2026-11-01", 3 * HOUR)
    plain, cached = RecordingIndex(str(tmp_path / "a.json")), RecordingIndex(str(tmp_path / "b.json"))
    cache = DirScanCache()
    plain.scan_edu(str(tmp_path), day_sub)
    cached.scan_edu(str(tmp_path), day_sub, None, cache)
    cached.scan_edu(str(tmp_path), day_sub, None, cache)             # 2 回目は落ち着いた日を使い回す
    assert cache.reused == 1
    for base in ("20261101_000001_a", "20261101_000002_b", "20261102_000001_c", "20261101_000009_wrong_day",
                 "20261101_000001_x", "20251001_000001_old", "nothing"):
        assert plain.edu_file(base) == cached.edu_file(base), base


def raw_header(freq=351200000):
    return struct.pack("<8sqqII16sB3x", b"T98RAW03", freq, 0, 4, 9, b"", 0)


def test_a_day_only_inventory_never_shrinks_the_pool_to_that_day(tmp_path):
    index = RecordingIndex(str(tmp_path / "index.json"))
    base12, base13, base13b = "20261112_000001_a", "20261113_000001_b", "20261113_000002_c"
    path = lambda b: str(tmp_path / "raw" / f"{b[:4]}-{b[4:6]}-{b[6:8]}" / f"{b}.t98raw")  # noqa: E731
    # 全日分が分かる前の部分更新は、在庫を作らない(作ると他の日の候補が消える)。
    index.set_raw_files([path(base13)], days={"20261113"})
    assert index._raw_files is None
    index.set_raw_files([path(base12), path(base13)])                # 全日分
    assert set(index._raw_files) == {base12, base13}
    # その日だけの更新は、その日の分だけを入れ替える。
    index.set_raw_files([path(base13b)], days={"20261113"})
    assert set(index._raw_files) == {base12, base13b} and index._raw_files[base13b] == path(base13b)


def test_the_fast_base_name_matches_splitext():
    from recording_index import _base_of
    for p in (r"D:\data\raw\2026-11-13\20261113_120000_000001_ch28_351200000_abc.t98raw",
              "raw/2026-11-13/x.t98raw", "plain.t98raw", "noext", r"D:\a.b\noext", ".hidden", "a.b.c"):
        assert _base_of(p) == os.path.splitext(os.path.basename(p))[0], p


# ---------------------------------------------------------------------------
# KeyTool._prepare_listing / 在庫の背景補完


class ListingTool:
    _prepare_listing = k.KeyTool._prepare_listing
    _schedule_inventory = k.KeyTool._schedule_inventory
    _complete_inventory = k.KeyTool._complete_inventory
    _save_index = k.KeyTool._save_index
    STARTUP_PREWARM_WAIT_S = 5

    def __init__(self, tmp_path, monkeypatch):
        import threading
        self.raw, self.edu = tmp_path / "raw", tmp_path / "edu"
        monkeypatch.setattr(k, "RAW_DIR", str(self.raw))
        monkeypatch.setattr(k, "EDU_DIR", str(self.edu))
        self._list_gen = 1
        self._listing_stage = None
        self._size_seen, self._raw_mtime, self._hdr_cache, self._sec_cache, self._dur_cache = {}, {}, {}, {}, {}
        self._index = RecordingIndex(str(tmp_path / "index.json"))
        self._index_path = str(tmp_path / "index.json")
        self._raw_bases = None
        self._dir_scan = DirScanCache()
        self._inventory_lock = threading.Lock()
        self._inventory_again = False
        self._list_ready = threading.Event()
        self._list_ready.set()
        self._closing = False

    def wait_inventory(self):
        for _ in range(200):
            if self._inventory_lock.acquire(blocking=False):
                self._inventory_lock.release()
                return
            time.sleep(0.01)
        raise AssertionError("the inventory did not finish")


@pytest.fixture
def library(tmp_path, monkeypatch):
    names = {"2026-11-12": ["20261112_000001_a", "20261112_000002_b"], "2026-11-13": ["20261113_000001_c"]}
    for day, bases in names.items():
        for base in bases:
            make(tmp_path / "raw", f"{day}/{base}.t98raw", raw_header() + bytes(36 * 5))
            make(tmp_path / "edu", f"{day}/{base}.jsonl")
    return ListingTool(tmp_path, monkeypatch)


def test_a_day_listing_reads_only_that_day_and_completes_the_inventory_after(library):
    tool = library
    files = tool._prepare_listing(1, frozenset({"20261113"}))
    assert [os.path.basename(p) for p in files] == ["20261113_000001_c.t98raw"]
    assert tool._raw_bases is None                         # 一部の日だけでは索引を整理しない
    tool.wait_inventory()
    assert set(tool._raw_bases) == {"20261112_000001_a", "20261112_000002_b", "20261113_000001_c"}
    assert set(tool._index._raw_files) == set(tool._raw_bases)
    assert tool._index.edu_file("20261112_000001_a") is not None


def test_a_listing_of_all_days_sets_the_inventory_at_once(library):
    tool = library
    assert len(tool._prepare_listing(1)) == 3
    assert len(tool._raw_bases) == 3 and len(tool._index._raw_files) == 3
    assert not tool._inventory_lock.locked()


def test_a_day_listing_does_not_prune_other_days_from_the_saved_index(library, tmp_path):
    tool = library
    tool._index.put_header("20261112_000001_a", (1, 2), (351200000, "", False))
    tool._index.put_header("20261113_000001_c", (1, 2), (351200000, "", False))
    tool._prepare_listing(1, frozenset({"20261113"}))
    tool._save_index()                                      # 部分一覧のあと(keep=None: 整理しない)
    saved = RecordingIndex(tool._index_path)
    assert set(saved._headers) == {"20261112_000001_a", "20261113_000001_c"}
    tool.wait_inventory()                                   # 全日分が分かった後は、本当に消えたものだけ落とす
    os.remove(tool.raw / "2026-11-12" / "20261112_000001_a.t98raw")
    tool._dir_scan.forget()
    tool._complete_inventory()
    assert set(RecordingIndex(tool._index_path)._headers) == {"20261113_000001_c"}


def test_a_recording_that_appears_is_in_the_next_day_listing(library):
    tool = library
    tool._prepare_listing(1, frozenset({"20261113"}))
    tool.wait_inventory()
    make(tool.raw, "2026-11-13/20261113_000009_new.t98raw", raw_header())
    files = tool._prepare_listing(1, frozenset({"20261113"}))
    assert sorted(os.path.basename(p) for p in files) == ["20261113_000001_c.t98raw", "20261113_000009_new.t98raw"]
    assert "20261113_000009_new" in tool._index._raw_files


def test_the_row_caches_are_filled_only_for_the_listed_rows(library):
    tool = library
    files = tool._prepare_listing(1, frozenset({"20261113"}))
    assert set(tool._size_seen) == set(files)
    size = os.path.getsize(files[0])
    assert tool._dur_cache[files[0]] == k.raw_duration_from_size(size) and tool._dur_cache[files[0]] > 0


def test_an_inventory_requested_during_a_run_runs_again(library):
    tool = library
    import threading
    release, started = threading.Event(), threading.Event()
    runs = []
    original = tool._complete_inventory

    def slow():
        runs.append(1)
        started.set()
        release.wait(3)
        original()

    tool._complete_inventory = slow
    tool._prepare_listing(1, frozenset({"20261113"}))
    assert started.wait(3)
    tool._prepare_listing(1, frozenset({"20261113"}))        # 補完中の 2 回目の更新
    release.set()
    tool.wait_inventory()
    assert len(runs) == 2
