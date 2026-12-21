# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""録音フォルダの差分走査。

録音は 1 日に約 1.2 万件ずつ増える(raw/<yyyy-MM-dd>/ と edu/<yyyy-MM-dd>/)。一覧の更新は起動時と
絞り込みを変えるたびに起きるが、そのつど全日分のフォルダを列挙し直すと、ライブラリが育つほど
遅くなる(1 件あたり約 10 µs: 10 万件で約 1 秒)。

日付フォルダの列挙結果を覚え、フォルダの最終更新時刻が前回と同じで、しかも十分前(SETTLE_NS)なら
使い回す。NTFS ではフォルダ内のファイルの作成・削除・改名でフォルダの更新時刻が変わるので、
増減は必ず拾える。変わらないのは「既存ファイルの中身が伸びる」ことだけで、録音中の raw と edu が
これに当たる。録音中のファイルがあるフォルダは作成時刻から数分は新しいままなので、SETTLE_NS(1 時間)
より新しいフォルダは毎回列挙し直す。

フォルダの更新時刻は親の列挙結果(DirEntry)ではなく、フォルダ自体を os.stat して得る。NTFS は親の
ディレクトリ索引にある子フォルダの更新時刻を遅れて書くことがあるため。

列挙と一覧の組み立ては C が Python のオブジェクトを直接作る(native_ui/src/scan_codec_py.c、
core.native_settings)。C が扱わないフォルダ(リパースポイント等)と、ライブラリが無いときは下の従来の経路。
"""
import os
import threading
import time
from core import native_settings
from core.audio.recording_scan_native import directory as native_directory
from core.audio.recording_index_native import folder_stamp as native_folder_stamp, reusable as native_reusable

SETTLE_NS = 3600 * 10**9   # フォルダの最終更新からこれ以上経っていれば「落ち着いた」とみなす


def join_name(folder, name):
    """os.path.join(folder, name) の速い版(ファイル名は区切り文字を含まない)。
    DirEntry.path と同じ形("<フォルダ><区切り><名前>")。1 件 約 3 µs の join が 19 万件で 0.65 秒だった。"""
    if folder and folder[-1] in "\\/":
        return folder + name
    return folder + os.sep + name


def _scan_library(name):
    """The settings store library when it has ``name`` (an older build may not)."""
    library = native_settings.library()
    return library if library is not None and hasattr(library, name) else None


def scan_listing(path, ext):
    """(files [(名前, サイズ, 更新時刻 ns)], サブフォルダ名, エラー) を C で。扱えないフォルダは None。"""
    library = _scan_library("scan_directory")
    path = os.fspath(path)
    # ext may be a tuple of extensions (str.endswith in the Python path): only one str goes to C.
    if (library is None or not isinstance(path, str) or not isinstance(ext, str) or not path or "\0" in path
            or "\0" in ext):
        return None
    listing = library.scan_directory(path, ext)
    return None if listing is NotImplemented else listing


def joined_files(folder, listing):
    """[(join_name(folder, 名前), サイズ, 更新時刻 ns)]。"""
    library = _scan_library("joined_files")
    if library is not None and isinstance(folder, str) and type(listing) is list:
        joined = library.joined_files(folder, os.sep, listing)
        if joined is not NotImplemented:
            return joined
    return [(join_name(folder, name), size, mtime) for name, size, mtime in listing]


def day_folder(name):
    """"yyyyMMdd_..." というファイル名 → 日付サブフォルダ名 "yyyy-MM-dd"。取れなければ None。"""
    b = name[max(name.rfind("\\"), name.rfind("/")) + 1:]
    return f"{b[0:4]}-{b[4:6]}-{b[6:8]}" if len(b) >= 8 and b[:8].isdigit() else None


def is_day_folder(name):
    """raw/edu の日付サブフォルダ名 "yyyy-MM-dd"。"""
    return (len(name) == 10 and name[4] == "-" and name[7] == "-" and name[:4].isdigit()
            and name[5:7].isdigit() and name[8:].isdigit())


def files_in_dir(path, ext):
    """path 直下の ext ファイル [(名前, サイズ, 更新時刻 ns)]。覚えずに毎回列挙する(下は見ない)。"""
    listing = scan_listing(path, ext)
    if listing is not None:
        return listing[0]
    native = native_directory(path, ext)
    if native is not None:
        return [(name, size, stamp) for name, size, stamp, directory in native[0] if not directory]
    out = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False) and entry.name.endswith(ext):
                        st = entry.stat()
                        out.append((entry.name, st.st_size, st.st_mtime_ns))
                except OSError:
                    continue
    except OSError:
        pass
    return out


def folder_for_day(day):
    """"yyyyMMdd"(ファイル名先頭の日付)→ 日付サブフォルダ名 "yyyy-MM-dd"。"""
    return f"{day[0:4]}-{day[4:6]}-{day[6:8]}"


class DirScanCache:
    """日付フォルダごとの列挙結果を覚える。複数のスレッドから使える(列挙は同時に走ってよい)。"""

    def __init__(self, settle_ns=None, clock=time.time_ns, native_cache=False):
        self._settle_ns = SETTLE_NS if settle_ns is None else settle_ns
        self._clock = clock
        self._native_cache = native_cache
        self._lock = threading.Lock()
        self._dirs = {}        # フォルダのパス -> (更新時刻 ns, [(名前, サイズ, 更新時刻 ns), ...])
        self._derived = {}     # (フォルダのパス, 種類) -> (元の列挙結果, 作った結果)
        self._joined = {}      # (フォルダのパス, 拡張子) -> (更新時刻 ns, [(パス, サイズ, 更新時刻 ns)]): scan_tree 用
        self.scanned = 0       # 列挙し直したフォルダ数(試験・診断用)
        self.reused = 0        # 使い回したフォルダ数
        self.generation = 0    # forget のたびに増える(このキャッシュの外に列挙結果を覚える側が見る)

    def forget(self):
        """覚えた結果を全部捨てる(次の走査は全フォルダを列挙し直す)。"""
        with self._lock:
            self._dirs.clear()
            self._derived.clear()
            self._joined.clear()
            self.generation += 1

    def folder_stamp(self, path):
        """フォルダの更新時刻 ns。読めなければ None(その列挙は空として扱い、覚えない)。"""
        native = native_folder_stamp(path) if self._native_cache else None
        if native is not None:
            stamp, error = native
            return None if error else stamp
        try:
            return os.stat(path).st_mtime_ns
        except OSError:
            return None

    def settled(self, stamp, remembered):
        """更新時刻 remembered(覚えていなければ None)の時に取った列挙結果を、いま stamp のフォルダで
        使い回してよいか: 更新時刻が同じで、しかも十分前(SETTLE_NS)のとき。"""
        now = self._clock()
        cached = None if remembered is None else (remembered, None)
        reuse = native_reusable(now, stamp, self._settle_ns, cached) if self._native_cache else None
        if reuse is None:
            age = now - stamp
            reuse = remembered is not None and remembered == stamp and age > 0 and age > self._settle_ns
        return reuse

    def derived(self, path, kind, listing, build):
        """フォルダの列挙結果 listing から build(listing) で作った結果を、同じ列挙結果が
        使い回されている間は覚えておく(落ち着いたフォルダで毎回やり直すパスの組み立て等)。
        列挙し直された(別のリストになった)ら作り直す。"""
        with self._lock:
            kept = self._derived.get((path, kind))
            if kept is not None and kept[0] is listing:
                return kept[1]
        built = build(listing)
        with self._lock:
            self._derived[(path, kind)] = (listing, built)
        return built

    # ---- 1 フォルダ(サブフォルダは見ない) ----
    def _files_in(self, path, ext):
        """path 直下の ext ファイル [(名前, サイズ, 更新時刻 ns)] と、サブフォルダのパスの一覧。

        落ち着いたフォルダで前回と更新時刻が同じなら、覚えた結果をそのまま返す。
        サブフォルダがあるフォルダは覚えない(サブフォルダの中身の増減は親の更新時刻に出ない)。
        """
        stamp = self.folder_stamp(path)
        if stamp is None:
            return [], []
        with self._lock:
            cached = self._dirs.get(path)
            reuse = self.settled(stamp, None if cached is None else cached[0])
            if reuse:
                self.reused += 1
                return cached[1], []
        listing = scan_listing(path, ext)
        native = native_directory(path, ext) if listing is None else None
        if listing is not None:
            entries, names, error = listing
            if error:
                return [], []
            subdirs = [join_name(os.fspath(path), name) for name in names]
        elif native is not None:
            listing, error = native
            if error:
                return [], []
            entries = [(name, size, stamp) for name, size, stamp, directory in listing if not directory]
            subdirs = [join_name(os.fspath(path), name) for name, size, stamp, directory in listing if directory]
        else:
            entries, subdirs = [], []
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                subdirs.append(entry.path)
                            elif entry.name.endswith(ext):
                                st = entry.stat()
                                entries.append((entry.name, st.st_size, st.st_mtime_ns))
                        except OSError:
                            continue
            except OSError:
                return [], []
        with self._lock:
            self.scanned += 1
            if subdirs:
                self._dirs.pop(path, None)
            else:
                self._dirs[path] = (stamp, entries)
        return entries, subdirs

    def _joined_in(self, path, ext):
        """(joined_files(path, ...), サブフォルダのパス) を、名前の一覧を覚えずに。_files_in と derived を
        合わせたものと同じ結果・同じ数え方: 落ち着いたフォルダでは前回作った同じリストを返す。覚えるのは
        フォルダの更新時刻と組み立てたリストだけ(名前・サイズ・時刻のタプルは捨てる: 11 万件で約 24 MB)。
        C で列挙できないフォルダは None(呼び出し側が従来の経路で扱う)。"""
        if not isinstance(path, str) or _scan_library("scan_directory") is None or not isinstance(ext, str):
            return None
        stamp = self.folder_stamp(path)
        if stamp is None:
            return [], []
        key = (path, ext)
        with self._lock:
            kept = self._joined.get(key)
            if kept is not None and self.settled(stamp, kept[0]):
                self.reused += 1
                return kept[1], []
        listing = scan_listing(path, ext)
        if listing is None:
            return None
        entries, names, error = listing
        if error:
            return [], []
        subdirs = [join_name(path, name) for name in names]
        joined = joined_files(path, entries)
        with self._lock:
            self.scanned += 1
            if subdirs:
                self._joined.pop(key, None)
            else:
                self._joined[key] = (stamp, joined)
        return joined, subdirs

    def day_files(self, path, ext):
        """日付フォルダ直下の ext ファイル [(名前, サイズ, 更新時刻 ns)](edu の列挙用。下は見ない)。"""
        return self._files_in(path, ext)[0]

    # ---- raw のツリー ----
    def scan_tree(self, root, ext, folders=None):
        """root 以下(日付サブフォルダと旧フラット配置)の ext ファイルを [(パス, サイズ, 更新時刻 ns)] で返す。

        folders(日付サブフォルダ名の集合)を渡すと、root 直下の日付サブフォルダのうちそれ以外は見ない
        (旧フラット配置のファイルと、日付名でないサブフォルダは常に見る)。
        """
        out = []
        if not os.path.isdir(root):
            return out
        generic = []   # 覚えずに毎回たどるサブフォルダ(日付名でない、または中にサブフォルダがある)
        try:
            with os.scandir(root) as it:
                top = list(it)
        except OSError:
            return out
        for entry in top:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not is_day_folder(entry.name):
                        generic.append(entry.path)
                        continue
                    if folders is not None and entry.name not in folders:
                        continue
                    got = self._joined_in(entry.path, ext)
                    if got is None:
                        files, subdirs = self._files_in(entry.path, ext)
                        folder = entry.path
                        got = (self.derived(folder, ext, files,
                                            lambda listing, folder=folder: joined_files(folder, listing)), subdirs)
                    out.extend(got[0])
                    generic.extend(got[1])
                elif entry.name.endswith(ext):
                    st = entry.stat()
                    out.append((entry.path, st.st_size, st.st_mtime_ns))
            except OSError:
                continue
        while generic:
            try:
                with os.scandir(generic.pop()) as it:
                    for entry in it:
                        if entry.is_dir(follow_symlinks=False):
                            generic.append(entry.path)
                        elif entry.name.endswith(ext):
                            try:
                                st = entry.stat()
                            except OSError:
                                continue
                            out.append((entry.path, st.st_size, st.st_mtime_ns))
            except OSError:
                continue
        return out

