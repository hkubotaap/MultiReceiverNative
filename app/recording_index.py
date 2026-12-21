# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツールの録音要約インデックス(data/recording_index.json)。

絞り込み・一覧の後埋めは録音ごとに raw のヘッダと edu(jsonl)を読む。1日 1.8 万件だと
ファイルを開くだけで初回約4分かかり(2026-10-13 実測: ヘッダ 113 s + edu 126 s)、
ツールを閉じるとメモリ上のキャッシュは消えていた。録音は書き終われば変わらないので、
読んだ結果をファイルのサイズ・更新時刻と一緒に保存し、次回からは開かずに済ませる。

  r: raw の [size, mtime_ns, freq, csm, secret]   (read_header_info の結果)
  e: edu の [size, mtime_ns, *EDU_FIELDS]   (制御情報と記録上の内部欠落の要約)

サイズと更新時刻はディレクトリ列挙(scandir)で得るので照合にファイルアクセスは要らない。
どちらかが変われば(録音中で伸びた・ヘッダが後から書かれた)その録音だけ読み直す。

ファイルの読み込み(版の移行を含む)と保存は C で行う(native_ui/src/index_codec_py.c、core.native_settings)。
C が判断できない内容のときと、ライブラリが無いときは、下の _reference_load / Python の書き出しを使う。

r と e の対応表も C が持つ(native_ui/src/index_maps_py.c): 1 録音ごとのタプルと要約 dict(10 万件で約 120 MB)の
代わりに、値を型付きの 9 バイトで詰めて持つ。Python からは読み取り専用の対応表(_TableView)に見え、
値は元の dict と同じ形・同じキー順で作り直して返す。ライブラリが無いときは従来どおり dict で持つ。
"""
from collections.abc import Mapping
import json
from dataclasses import dataclass
from datetime import datetime
import os
import threading
import time

from core import native_settings, settings_files
from core.analysis.recording_quality import GAP_FIELDS
from recording_scan import day_folder, files_in_dir, is_day_folder, join_name, scan_listing
from core.audio.recording_scan_native import directory as native_directory
from core.audio.recording_index_native import load_index as native_load_index, save_index as native_save_index

VERSION = 5
# v2 の edu 要約は SACCH 種別0 だけで UC を数えていた。種別は 2026-10-29 から edu に
# 記録されたので、それ以降の録音の要約だけ作り直す(古い edu は種別なし=0 扱いで同じ結果)。
V2_STALE_UC_FROM = "20261029"
# v4: 種別2(拡張秘話)も信頼する制御情報にし、秘話(sec)・拡張秘話(ext)を要約に加えた。
# 種別の無い 2026-10-29 より前の edu は種別2を含まないので、v3 の値に sec/ext を足せば同じ。
# それ以降の v3 要約だけ作り直す。v2 は従来どおり 10-29 より前だけ使い、sec/ext を足す。
V3_STALE_FROM = V2_STALE_UC_FROM
# v5 adds the observed RALCWI secondary-control privacy hint. Rebuild only
# RALCWI summaries from v4; unrelated AMBE summaries and RAW headers stay valid.
EDU_FIELDS_V4 = ("tot", "okc", "okp", "voice", "traffic", "uc", "mk") + GAP_FIELDS + ("sec", "ext")
EDU_FIELDS = EDU_FIELDS_V4 + ("rsec",)
EDU_FIELDS_V3 = EDU_FIELDS_V4[:-2]
# 最近書かれた edu は録音中で伸びている途中かもしれない: 列挙時の値でなくその場で stat する。
LIVE_EDU_NS = 120 * 10**9


def recording_time(base):
    try:
        return datetime.strptime(base[:22], "%Y%m%d_%H%M%S_%f").timestamp()
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True)
class PoolRecording:
    base: str
    path: str | None
    raw_stamp: tuple
    edu_stamp: tuple
    frequency: int
    csm: str
    summary: dict
    analysis: dict | None


def _base_of(path):
    """録音パス → ベース名(拡張子なし)。os.path.splitext(os.path.basename(path))[0] の速い版。"""
    name = path[max(path.rfind("\\"), path.rfind("/")) + 1:]
    head, dot, _ext = name.rpartition(".")
    return head if dot and head else name


def edu_summary_from(values):
    if len(values) == len(EDU_FIELDS_V3):
        # before 2026-10-29 no frame had MsgType 2: the RAW header's secret flag is complete
        values = list(values)+[None, False, None]
    elif len(values) == len(EDU_FIELDS_V4):
        values = list(values)+[None]
    if len(values) != len(EDU_FIELDS):
        raise ValueError("Incomplete recording summary")
    summary = dict(zip(EDU_FIELDS, values))
    tot, okc = summary["tot"], summary["okc"]
    summary["crc_pct"] = 100.0 * okc / tot if tot else None
    return summary


def _edu_top(edu_dir):
    """Snapshot the flat EDU files and direct subdirectories, without recursion."""
    listing = scan_listing(edu_dir, ".jsonl")
    library = native_settings.library()
    if listing is not None and hasattr(library, "edu_flat"):   # built in C
        files, names, error = listing
        if error:
            return {}, []
        path = os.fspath(edu_dir)
        return library.edu_flat(path, os.sep, files), [(name, join_name(path, name)) for name in names]
    native = native_directory(edu_dir, ".jsonl")
    if native is not None:
        rows, error = native
        if error:
            return {}, []
        path = os.fspath(edu_dir)
        flat, subdirs = {}, []
        for name, size, stamp, directory in rows:
            full = join_name(path, name)
            if directory:
                subdirs.append((name, full))
            else:
                flat[name[:-6]] = (full, size, stamp)
        return flat, subdirs
    flat = {}
    try:
        with os.scandir(edu_dir) as top:
            entries = list(top)
    except OSError:
        entries = []
    subdirs = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                subdirs.append((entry.name, entry.path))
            elif entry.name.endswith(".jsonl"):
                st = entry.stat()
                flat[entry.name[:-6]] = (entry.path, st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return flat, subdirs


class _TableView(Mapping):
    """Read-only view of one table of the C maps: what the dict held (values made again on each access)."""

    def __init__(self, library, maps, which):
        self._library, self._maps, self._which = library, maps, which

    def __getitem__(self, base):
        value = self._library.maps_get(self._maps, self._which, base)
        if value is None:
            raise KeyError(base)
        return value

    def __contains__(self, base):
        return self._library.maps_get(self._maps, self._which, base) is not None

    def __len__(self):
        return self._library.maps_len(self._maps, self._which)

    def __iter__(self):
        return iter(self._library.maps_keys(self._maps, self._which))


def _maps_library():
    library = native_settings.library()
    return library if library is not None and hasattr(library, "maps_new") else None


class _EduDayView(Mapping):
    """One day folder's EDU table held in C (edu_store_py.c), seen as the dict scan_edu once kept:
    base -> (path, size, mtime_ns). Values are made on access."""

    def __init__(self, library, store, day):
        self._library, self._store, self._day = library, store, day

    def __getitem__(self, base):
        found = self._library.edu_store_get(self._store, self._day, base)
        if not found:
            raise KeyError(base)
        return found

    def get(self, base, default=None):
        found = self._library.edu_store_get(self._store, self._day, base)
        return found if found else default

    def _items(self):
        return self._library.edu_store_items(self._store, self._day)

    def __len__(self):
        return len(self._items())

    def __iter__(self):
        return iter(self._items())


class _RawFilesView(Mapping):
    """The RAW inventory held in C (raw_index_py.c) seen as the {base: path} dict set_raw_files once made."""

    def __init__(self, library, index):
        self._library, self.index = library, index

    def __getitem__(self, base):
        path = self._library.raw_index_get(self.index, base)
        if path is None:
            raise KeyError(base)
        return path

    def get(self, base, default=None):
        path = self._library.raw_index_get(self.index, base)
        return default if path is None else path

    def __contains__(self, base):
        return self._library.raw_index_get(self.index, base) is not None

    def __len__(self):
        return self._library.raw_index_len(self.index)

    def __iter__(self):
        return iter(self._library.raw_index_items(self.index)[0])

    def items_lists(self):
        """([base, ...], [path, ...]) in the dict's order."""
        return self._library.raw_index_items(self.index)


def _edu_store_library():
    library = native_settings.library()
    return library if library is not None and hasattr(library, "edu_store_new") else None


class RecordingIndex:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()   # 絞り込み・色付け・並べ替えの各スレッドが保存しうる
        self._headers = {}    # base -> ((size, mtime_ns), (freq, csm, secret))
        self._edus = {}       # base -> ((size, mtime_ns), summary dict)
        # Both maps in C (views above) when the library has them; else the dicts.
        self._library = _maps_library()
        self._maps = self._library.maps_new(EDU_FIELDS + ("crc_pct",)) if self._library is not None else None
        if self._maps is not None:
            self._headers = _TableView(self._library, self._maps, 0)
            self._edus = _TableView(self._library, self._maps, 1)
        # edu の場所: 列挙したフォルダごと {"": 旧フラット配置, "yyyy-MM-dd": 日付サブフォルダ} の
        # base -> (path, size, mtime_ns)。None = edu フォルダ未列挙。日付サブフォルダの表は、日付の判定が
        # day_folder なら C が持つ(edu_store_py.c: 11 万件で約 65 MB の dict とタプルの代わり)。C の扱わない
        # フォルダと旧フラット配置はここの dict。_edu_parts はその両方を合わせて見せる(試験・診断用)。
        self._edu_py_parts = None
        self._edu_library = _edu_store_library()
        self._edu_store = None         # C の表(day_folder で走査した時に作る)
        self._edu_stamps = {}          # 日付 -> C の表を取った時のフォルダ更新時刻(使い回しの判定)
        self._edu_generation = None    # その更新時刻を覚えた DirScanCache の generation
        self._edu_views = {}           # 日付 -> (表の版, _EduDayView): 使い回した表は同じ見え方のまま
        self._edu_complete = False   # 全日付サブフォルダを列挙済み(無い日は edu 無し)
        self._edu_dir = None
        self._day_sub = None
        self._raw_files = None
        self._analysis = {}
        self._pool_map = None
        self._dirty = False
        self._load()

    # ---- 保存 ----
    def _load(self):
        if self._maps is not None:
            loaded = self._library.maps_load(self._maps, os.fspath(self.path), EDU_FIELDS, len(EDU_FIELDS_V3),
                                             len(EDU_FIELDS_V4), VERSION, V3_STALE_FROM)
            if loaded is None:   # unreadable: nothing loaded, as OSError below
                return
            if loaded is not NotImplemented:
                self._analysis, dirty = loaded
                if dirty:
                    self._dirty = True
                return
            self._reference_load()
            return
        library = native_settings.library()
        if library is not None and hasattr(library, "load_recording_index"):   # an older build lacks it
            loaded = library.load_recording_index(os.fspath(self.path), EDU_FIELDS, len(EDU_FIELDS_V3),
                                                  len(EDU_FIELDS_V4), VERSION, V3_STALE_FROM)
            if loaded is None:   # unreadable: nothing loaded, as OSError below
                return
            if loaded is not NotImplemented:
                self._headers, self._edus, self._analysis, dirty = loaded
                if dirty:
                    self._dirty = True   # keep headers, rebuild summaries with gap metadata
                return
        self._reference_load()

    def _reference_load(self):
        if self._maps is not None:   # read into dicts, then into the C maps
            maps, self._headers, self._edus = self._maps, {}, {}
            try:
                self._reference_read()
            finally:
                headers, edus = self._headers, self._edus
                self._headers = _TableView(self._library, maps, 0)
                self._edus = _TableView(self._library, maps, 1)
                self._library.maps_fill(maps, headers, edus)
            return
        self._reference_read()

    def _reference_read(self):
        try:
            handled, data = native_load_index(self.path)
            if not handled:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
            version = data.get("version")
            if version not in (1, 2, 3, 4, VERSION):
                return
            for base, entry in data.get("records", {}).items():
                r, e = entry.get("r"), entry.get("e")
                if r:
                    self._headers[base] = ((r[0], r[1]), (r[2], r[3], r[4]))
                if e and (version == VERSION or version == 4 and not base.endswith("_ralcwi")
                          or version in (2, 3) and base[:8] < V3_STALE_FROM):
                    self._edus[base] = ((e[0], e[1]), edu_summary_from(e[2:]))
                if (isinstance(entry.get("a"), list) and len(entry["a"]) == 4
                        and entry["a"][3] == 1 and isinstance(entry["a"][2], dict)):
                    self._analysis[base] = entry["a"]
            if version != VERSION:
                self._dirty = True  # keep headers, rebuild summaries with gap metadata
        except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
            self._headers, self._edus, self._analysis = {}, {}, {}

    def save(self, keep=None):
        """変更があれば書く。keep(ベース名の集合)を渡すと、それ以外(削除された録音)を落とす。"""
        with self._save_lock:
            return self._save(keep)

    def _save(self, keep):
        with self._lock:
            if keep is not None:
                if self._maps is not None and self._library.maps_prune(self._maps, keep):
                    self._dirty = True
                    self._pool_map = None
                for table in ((self._analysis,) if self._maps is not None else
                              (self._headers, self._edus, self._analysis)):
                    for base in [b for b in table if b not in keep]:
                        del table[base]
                        self._dirty = True
                        self._pool_map = None
            if not self._dirty:
                return False
            # The file's bytes straight from the maps in C, or the records dict for the Python writer.
            library = native_settings.library()
            if self._maps is not None:
                data = self._library.maps_encode(self._maps, self._analysis, EDU_FIELDS, VERSION)
            else:
                data = (library.encode_recording_index(self._headers, self._edus, self._analysis, EDU_FIELDS, VERSION)
                        if library is not None and hasattr(library, "encode_recording_index") else NotImplemented)
            if data is NotImplemented:
                data = None
                records = {}
                for base, (stamp, info) in self._headers.items():
                    records[base] = {"r": [*stamp, *info]}
                for base, (stamp, summary) in self._edus.items():
                    records.setdefault(base, {})["e"] = [*stamp, *(summary[k] for k in EDU_FIELDS)]
                for base, analysis in self._analysis.items():
                    records.setdefault(base, {})["a"] = analysis
            self._dirty = False
        tmp = self.path + ".tmp"
        try:
            if data is not None:
                settings_files.save(self.path, tmp, data, policy=settings_files.RETRY_NONE)
                return True
            if native_save_index(self.path, {"version": VERSION, "records": records}):
                return True
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "records": records}, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path)
            return True
        except OSError:
            with self._lock:
                self._dirty = True
            return False

    # ---- raw ヘッダ ----
    def header(self, base, stamp):
        if self._maps is not None:
            return self._library.maps_lookup(self._maps, 0, base, stamp)
        entry = self._headers.get(base)
        return entry[1] if entry and entry[0] == stamp else None

    def put_header(self, base, stamp, info):
        with self._lock:
            value = tuple(stamp), tuple(info)
            if self._maps is not None:
                if self._library.maps_put(self._maps, 0, base, value):
                    self._pool_map = None
                    self._dirty = True
            elif self._headers.get(base) != value:
                self._headers[base] = value
                self._pool_map = None
                self._dirty = True

    # ---- edu ----
    def scan_edu(self, edu_dir, day_sub, folders=None, cache=None):
        """edu フォルダを列挙して、base -> (path, size, mtime_ns) を引けるようにする。_edu_path と同じく、
        日付サブフォルダ(ファイル名の日付と一致するもの)を edu 直下(旧配置)より優先する。

        folders(日付サブフォルダ名 "yyyy-MM-dd" の集合)を渡すと、そのサブフォルダだけを列挙し直し、
        他は前回の結果のままにする(一度も列挙していない日は edu_file が必要な時に直接調べる)。
        edu 直下の旧配置は毎回見る。cache(recording_scan.DirScanCache)を渡すと、落ち着いた
        サブフォルダの列挙結果を使い回す。"""
        flat, subdirs = _edu_top(edu_dir)
        parts = {}
        library = self._edu_library
        store = None
        if day_sub is day_folder and library is not None:
            if self._edu_store is None:
                self._edu_store = library.edu_store_new()
            store = self._edu_store
            generation = getattr(cache, "generation", None)
            if generation != self._edu_generation:     # forget(): the remembered stamps go with it
                self._edu_stamps = {}
                self._edu_generation = generation
        native_days = set()
        for sub_name, sub_path in subdirs:
            # day_sub(base) は日付名しか返さないので、日付名でないサブフォルダからは何も拾えない。
            if not is_day_folder(sub_name) or folders is not None and sub_name not in folders:
                continue
            if store is not None and isinstance(sub_path, str) and self._scan_edu_day(store, sub_name, sub_path, cache):
                native_days.add(sub_name)
                continue
            def build(files, sub_name=sub_name, sub_path=sub_path):
                library = native_settings.library()
                if (day_sub is day_folder and library is not None and hasattr(library, "edu_day_part")
                        and isinstance(sub_path, str) and type(files) is list):
                    part = library.edu_day_part(sub_path, os.sep, sub_name, files)   # the same map, in C
                    if part is not NotImplemented:
                        return part
                part = {}
                for name, size, mtime_ns in files:
                    base = name[:-6]
                    if day_sub(base) == sub_name:
                        part[base] = (join_name(sub_path, name), size, mtime_ns)
                return part
            if cache is None:
                parts[sub_name] = build(files_in_dir(sub_path, ".jsonl"))
            else:
                # 使い回された列挙結果からは、同じ対応表をもう一度作らない(95,000 件で約 0.4 秒)。
                parts[sub_name] = cache.derived(sub_path, "edu", cache.day_files(sub_path, ".jsonl"), build)
        with self._lock:
            old = self._edu_py_parts
            partial = folders is not None and old is not None
            if partial:
                kept = {name: part for name, part in old.items() if name != "" and name not in folders}
                kept.update(parts)
            else:
                kept = parts
            for name in native_days:
                kept.pop(name, None)
            kept[""] = flat
            if self._edu_store is not None:
                # A day is held in C or here, never both; a full scan keeps only the days it saw.
                days = library.edu_store_days(self._edu_store)
                drop = [d for d in days if d not in native_days and (not partial or d in folders or d in kept)]
                if drop:
                    library.edu_store_drop(self._edu_store, drop)
                    for d in drop:
                        self._edu_stamps.pop(d, None)
            self._edu_py_parts = kept
            self._edu_complete = folders is None
            self._edu_dir, self._day_sub = edu_dir, day_sub

    def _scan_edu_day(self, store, day, path, cache):
        """One day folder into the C table: True when it is held there now, False when the Python code takes it
        (a folder C does not list, a failed listing or folder stamp). With a DirScanCache the table is kept while
        the folder is settled, by the rules DirScanCache keeps its own listings."""
        library = self._edu_library
        if cache is not None:
            stamp = cache.folder_stamp(path)
            if stamp is None:
                self._edu_stamps.pop(day, None)
                return False
            remembered = self._edu_stamps.get(day)
            if (cache.settled(stamp, remembered) and library.edu_store_version(store, day) is not None):
                with cache._lock:
                    cache.reused += 1
                return True
        listed = library.edu_store_scan(store, day, path, os.sep)
        if listed is NotImplemented:
            self._edu_stamps.pop(day, None)
            return False
        _count, subdirs, error = listed
        if cache is None:
            return True                 # files_in_dir: what was listed, an error or not
        with cache._lock:
            cache.scanned += 1
        if error:                       # DirScanCache gives no files for a failed listing
            library.edu_store_drop(store, [day])
            self._edu_stamps.pop(day, None)
            return False
        if subdirs:
            self._edu_stamps.pop(day, None)     # a folder with subfolders is listed again every time
        else:
            self._edu_stamps[day] = stamp
        return True

    @property
    def _edu_parts(self):
        """{folder: {base: (path, size, mtime_ns)}}: the Python parts and the C tables as views, or None."""
        parts = self._edu_py_parts
        if parts is None:
            return None
        merged = dict(parts)
        if self._edu_store is not None:
            library = self._edu_library
            for day in library.edu_store_days(self._edu_store):
                version = library.edu_store_version(self._edu_store, day)
                kept = self._edu_views.get(day)
                if kept is None or kept[0] != version:
                    kept = self._edu_views[day] = (version, _EduDayView(library, self._edu_store, day))
                merged[day] = kept[1]
        return merged

    @property
    def edu_scanned(self):
        return self._edu_py_parts is not None

    def _edu_lookup(self, folder, base):
        """列挙していない日付サブフォルダの edu を直接調べる(部分更新の間だけ要る)。"""
        path = os.path.join(self._edu_dir, folder, base + ".jsonl")
        try:
            st = os.stat(path)
        except OSError:
            return None
        return path, st.st_size, st.st_mtime_ns

    def edu_file(self, base):
        """(path, (size, mtime_ns)) か None(edu なし)。書き途中らしい edu はその場で stat。"""
        parts = self._edu_py_parts
        found = None
        folder = self._day_sub(base) if self._day_sub is not None else None
        if folder is not None:
            part = parts.get(folder)
            in_c = (False if part is not None or self._edu_store is None
                    else self._edu_library.edu_store_get(self._edu_store, folder, base))
            if part is not None:
                found = part.get(base)
            elif in_c is not False:
                found = in_c
            elif not self._edu_complete:
                found = self._edu_lookup(folder, base)
        if found is None:
            found = parts.get("", {}).get(base)
        if found is None:
            return None
        path, size, mtime_ns = found
        if time.time_ns() - mtime_ns < LIVE_EDU_NS:
            try:
                st = os.stat(path)
            except OSError:
                return None
            size, mtime_ns = st.st_size, st.st_mtime_ns
        return path, (size, mtime_ns)

    def edu_summary(self, base, stamp):
        if self._maps is not None:
            return self._library.maps_lookup(self._maps, 1, base, stamp)
        entry = self._edus.get(base)
        return entry[1] if entry and entry[0] == stamp else None

    def put_edu(self, base, stamp, summary):
        with self._lock:
            value = tuple(stamp), summary
            if self._maps is not None:
                if self._library.maps_put(self._maps, 1, base, value):
                    self._pool_map = None
                    self._dirty = True
            elif self._edus.get(base) != value:
                self._edus[base] = value
                self._pool_map = None
                self._dirty = True

    def set_raw_files(self, files, sizes=None, mtimes=None, days=None):
        """Reuse the listing inventory; pool selection never opens all RAWs.

        days("yyyyMMdd" の集合)を渡すと、その日の録音だけを files で入れ替える(日付で絞った一覧。
        他の日は前回のまま。全日分の在庫がまだ無ければ作らない: 作ると他の日の候補が消える)。"""
        library = native_settings.library()
        if library is not None and hasattr(library, "raw_index_new"):
            # Held in C: the paths stay this list's str, the bases are bytes with an index (raw_index_py.c).
            with self._lock:
                old = self._raw_files
                if days is None:
                    paths = files
                elif isinstance(old, _RawFilesView):
                    bases, kept = old.items_lists()
                    # dict(old) without the days, then update(files): kept order first, then the new ones
                    paths = [path for base, path in zip(bases, kept) if base[:8] not in days]
                    paths.extend(files)
                else:
                    paths = None
                index = library.raw_index_new(paths) if paths is not None else NotImplemented
                if index is not NotImplemented:
                    self._raw_files = _RawFilesView(library, index)
                    self._pool_map = None
                    return
        inventory = library.raw_inventory(files) if library is not None and hasattr(library, "raw_inventory") \
            else NotImplemented
        if inventory is NotImplemented:
            inventory = {_base_of(path): path for path in files}
        with self._lock:
            if days is None:
                self._raw_files = inventory
            elif self._raw_files is not None:
                merged = dict(self._raw_files)
                for base in [b for b in merged if b[:8] in days]:
                    del merged[base]
                merged.update(inventory)
                self._raw_files = merged
            self._pool_map = None

    def put_analysis(self, base, raw_stamp, edu_stamp, metrics):
        if not metrics.get("complete") or raw_stamp is None or edu_stamp is None:
            return
        value = [list(raw_stamp), list(edu_stamp), dict(metrics), 1]
        with self._lock:
            if self._analysis.get(base) != value:
                self._analysis[base] = value
                self._dirty = True

    def pool_candidates(self, frequency, user_code, *, selected=None, maker=None, csm="", limit=64):
        """CH/trusted UC scope, then nearby time and usable voice evidence.

        Returned snapshots are hints: the caller validates selected files and
        their current EDU before using their audio. UC=0 is a real scope.
        """
        if type(user_code) is not int or not 0 <= user_code <= 511 or not frequency:
            return []
        selected_base = os.path.splitext(os.path.basename(selected))[0] if selected else None
        with self._lock:
            if self._pool_map is None and self._maps is not None:
                raw = self._raw_files
                self._pool_map = self._library.maps_pool(self._maps, raw.index if isinstance(raw, _RawFilesView) else raw)
            if self._pool_map is None:
                grouped = {}
                for base, (stamp, header) in self._headers.items():
                    edu = self._edus.get(base)
                    if (header[2] is not True or edu is None
                            or self._raw_files is not None and base not in self._raw_files):
                        continue
                    uc = edu[1].get("uc")
                    if type(uc) is int and 0 <= uc <= 511:
                        grouped.setdefault((header[0], uc), []).append(base)
                self._pool_map = grouped
            candidates = []
            for base in self._pool_map.get((frequency, user_code), ()):
                if base == selected_base:
                    continue
                raw_stamp, header = self._headers[base]
                edu_stamp, summary = self._edus[base]
                saved = self._analysis.get(base)
                analysis = (dict(saved[2]) if saved and saved[:2] == [list(raw_stamp), list(edu_stamp)]
                            else None)
                path = self._raw_files.get(base) if self._raw_files is not None else None
                candidates.append(PoolRecording(base, path, raw_stamp, edu_stamp, header[0], header[1],
                                                dict(summary), analysis))
        reference = recording_time(selected_base) if selected_base else None
        def rank(candidate):
            summary, analysis = candidate.summary, candidate.analysis
            when = recording_time(candidate.base)
            distance = abs(when - reference) if when is not None and reference is not None else 0
            quality = (0 if analysis and (analysis.get("model_blocks", 0) >= 2
                                         or analysis.get("longest_run80", 0) >= 4)
                       else 2 if analysis else 1)
            bursts, lost = summary.get("bursts", 0), summary.get("lost", 0)
            loss = lost / (bursts + lost) if bursts + lost else 1
            incompatible = bool(maker and summary.get("mk") not in (None, 0, maker))
            return (incompatible, int(distance // 900), quality, bool(csm and candidate.csm != csm),
                    loss, -min(summary.get("voice", 0), 100), distance, candidate.base)
        candidates.sort(key=rank)
        return candidates[:limit]
