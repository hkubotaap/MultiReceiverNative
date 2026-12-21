# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""データ整理: 録音・DQPSKデータ・利用監視ログを日付と種類で集計し、ごみ箱へ移す。

削除は常に Windows のごみ箱へ移す(元に戻せる)。対象と単位:
  recordings  録音一式  raw/<日付>/*.t98raw ・ edu/<日付>/*.jsonl ・ rec/<日付>/*.wav
  wav         WAVのみ   rec/<日付>/*.wav (raw があれば記録確認ツールで作り直せる)
  dqpsk       DQPSKデータ  dqpsk/<YYYYmmdd_...>/ (セッションのフォルダごと)
  monitor     利用監視ログ monitor/usage_<日付>.csv ・ monitor/sync_<日付>.jsonl(通話の頭の同期バースト記録)
  iq          IQ・測定記録 iq_capture/<日付_時刻>.cf32(+.json) ・ gain_compare/gain_compare_<日付_時刻>.csv
許可設定・別名・手入力の鍵・無線機ごとの集計(radio_stats.json)は対象にしない。

書き込み中のファイルは消さない: 最終更新が RECENT_SECONDS 以内のファイル(と、それを含む
DQPSK セッション)は飛ばす。録音中の raw は開いたままなので、Windows では移動自体も失敗する。
"""
import ctypes
import os
import re
import time
from dataclasses import dataclass, field

KINDS = ("recordings", "wav", "dqpsk", "monitor", "iq")
KIND_LABELS = {
    "recordings": "録音（raw・edu・WAV）",
    "wav": "WAVのみ",
    "dqpsk": "DQPSKデータ",
    "monitor": "利用監視ログ",
    "iq": "IQ・測定記録",
}
RECENT_SECONDS = 300
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_USAGE_LOG = re.compile(r"^(?:usage_(\d{4}-\d{2}-\d{2})\.csv|sync_(\d{4}-\d{2}-\d{2})\.jsonl)$")


def _name_day(name):
    """"yyyyMMdd_..." → "yyyy-MM-dd"。取れなければ None。"""
    if len(name) >= 8 and name[:8].isdigit():
        return f"{name[0:4]}-{name[4:6]}-{name[6:8]}"
    return None


@dataclass
class Entry:
    """削除の単位になるファイルかフォルダ。bytes/count は中身の合計、newest は最新の更新時刻。"""
    path: str
    bytes: int = 0
    count: int = 0
    newest: float = 0.0
    files: list = field(default_factory=list)   # フォルダなら [(path, size, mtime)]


@dataclass
class Usage:
    count: int = 0          # 録音=交信数(raw の数)、DQPSK=セッション数、ログ=ファイル数
    bytes: int = 0


class DataLayout:
    """データフォルダの場所。dqpsk_dir は設定で別の場所にできる。"""

    def __init__(self, data_dir, dqpsk_dir=None):
        self.data_dir = os.path.abspath(str(data_dir))
        self.raw = os.path.join(self.data_dir, "raw")
        self.edu = os.path.join(self.data_dir, "edu")
        self.rec = os.path.join(self.data_dir, "rec")
        self.monitor = os.path.join(self.data_dir, "monitor")
        self.iq_capture = os.path.join(self.data_dir, "iq_capture")       # 受信信号の記録 (IQ)
        self.gain_compare = os.path.join(self.data_dir, "gain_compare")   # ゲイン比較の結果
        self.dqpsk = os.path.abspath(str(dqpsk_dir)) if dqpsk_dir else os.path.join(self.data_dir, "dqpsk")


def _walk(path, ext=None):
    """path 以下のファイル [(path, size, mtime)]。ext は小文字の拡張子(None=全部)。"""
    out, pending = [], [path]
    while pending:
        try:
            with os.scandir(pending.pop()) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif ext is None or entry.name.lower().endswith(ext):
                        try:
                            st = entry.stat()
                        except OSError:
                            continue
                        out.append((entry.path, st.st_size, st.st_mtime))
        except OSError:
            continue
    return out


def _entry(path, files, ext_count=None):
    count = sum(1 for p, _, _ in files if ext_count is None or p.lower().endswith(ext_count))
    return Entry(path, sum(s for _, s, _ in files), count, max((m for _, _, m in files), default=0.0), files)


def _day_entries(root, ext):
    """root の日付フォルダと、直下に置かれた旧形式のファイルを日付ごとに。{day: [Entry]}。"""
    days = {}
    try:
        items = list(os.scandir(root))
    except OSError:
        return days
    for item in items:
        if item.is_dir(follow_symlinks=False) and _DAY.match(item.name):
            days.setdefault(item.name, []).append(_entry(item.path, _walk(item.path), ext))
        elif item.is_file() and item.name.lower().endswith(ext):
            day = _name_day(item.name)
            if day:
                st = item.stat()
                days.setdefault(day, []).append(Entry(item.path, st.st_size, 1, st.st_mtime))
    return days


class Inventory:
    """日付×種類ごとの削除単位。entries[(kind, day)] = [Entry]。

    recordings の Entry は raw・edu・rec(WAV) の3種を含み、wav はそのうち rec の分。
    容量の合計では二重に数えないよう、bytes_of("recordings") は WAV 込みの値を返す。
    """

    def __init__(self, layout):
        self.layout = layout
        self.entries = {}
        self.audio_counts = {}
        for root, ext, kind in ((layout.raw, ".t98raw", "audio"), (layout.edu, ".jsonl", "audio"),
                                (layout.rec, ".wav", "wav")):
            for day, entries in _day_entries(root, ext).items():
                if root == layout.raw:
                    self.audio_counts[day] = self.audio_counts.get(day, 0) + sum(e.count for e in entries)
                self.entries.setdefault((kind, day), []).extend(entries)
        try:
            sessions = [d for d in os.scandir(layout.dqpsk) if d.is_dir(follow_symlinks=False)]
        except OSError:
            sessions = []
        for item in sessions:
            day = _name_day(item.name)
            if day:
                self.entries.setdefault(("dqpsk", day), []).append(_entry(item.path, _walk(item.path)))
        try:
            logs = list(os.scandir(layout.monitor))
        except OSError:
            logs = []
        for item in logs:
            match = _USAGE_LOG.match(item.name)
            if match and item.is_file():
                st = item.stat()
                self.entries.setdefault(("monitor", match.group(1) or match.group(2)), []).append(
                    Entry(item.path, st.st_size, 1, st.st_mtime))

        # IQ・測定記録: 日付はファイル名(yyyyMMdd_HHmmss…)から。IQ の説明 .json は件数に数えない。
        for folder in (layout.iq_capture, layout.gain_compare):
            try:
                items = [item for item in os.scandir(folder) if item.is_file()]
            except OSError:
                items = []
            for item in items:
                day = _name_day(item.name[len("gain_compare_"):] if item.name.startswith("gain_compare_") else item.name)
                if not day:
                    continue
                st = item.stat()
                self.entries.setdefault(("iq", day), []).append(
                    Entry(item.path, st.st_size, 0 if item.name.endswith(".json") else 1, st.st_mtime))

    def days(self):
        return sorted({day for _, day in self.entries}, reverse=True)

    def targets(self, kind, day):
        """(kind, day) を消すときの Entry 一覧。"""
        if kind == "recordings":
            return self.entries.get(("audio", day), []) + self.entries.get(("wav", day), [])
        return self.entries.get((kind, day), [])

    def usage(self, kind, day):
        entries = self.targets(kind, day)
        size = sum(e.bytes for e in entries)
        if kind == "recordings":
            return Usage(self.audio_counts.get(day, 0), size)
        if kind in ("wav", "iq"):   # iq: captures and comparisons, not the captures' .json notes
            return Usage(sum(e.count for e in entries), size)
        return Usage(len(entries), size)

    def total_bytes(self, kinds=("recordings", "dqpsk", "monitor", "iq")):
        """kinds の合計容量。wav は recordings に含まれるので、recordings と一緒なら数えない。"""
        kinds = set(kinds)
        if "recordings" in kinds:
            kinds.discard("wav")
        return sum(self.usage(kind, day).bytes for kind in kinds for day in self.days())


def selection_paths(inventory, selection, now=None):
    """[(kind, day)] → ([(ごみ箱へ移すパス, バイト数, ファイル数)], 飛ばした書き込み中のファイル数)。

    フォルダは丸ごと移す(速い)。書き込み中のファイルを含む日付フォルダは、
    そのファイルを除いた中身を1つずつ移す。DQPSK セッションは書き込み中なら丸ごと飛ばす。
    """
    now = time.time() if now is None else now
    cutoff = now - RECENT_SECONDS
    kinds_by_day = {}
    for kind, day in selection:
        kinds_by_day.setdefault(day, set()).add(kind)
    targets, skipped = [], 0
    seen = set()
    for day, kinds in sorted(kinds_by_day.items()):
        if "recordings" in kinds:
            kinds.discard("wav")
        for kind in sorted(kinds):
            for entry in inventory.targets(kind, day):
                if entry.path in seen:
                    continue
                seen.add(entry.path)
                if entry.newest < cutoff:
                    targets.append((entry.path, entry.bytes, len(entry.files) or 1))
                elif entry.files and kind != "dqpsk":
                    for path, nbytes, mtime in entry.files:
                        if mtime < cutoff:
                            targets.append((path, nbytes, 1))
                        else:
                            skipped += 1
                else:
                    skipped += 1
    return targets, skipped


# --- 自動削除 -------------------------------------------------------------------

@dataclass
class CleanupPolicy:
    """keep_days[kind]: 今日を含めて残す日数(0=無期限)。cap_bytes: cap_kinds の合計上限(0=なし)。"""
    keep_days: dict = field(default_factory=lambda: {kind: 0 for kind in KINDS})
    cap_bytes: int = 0
    cap_kinds: tuple = ("recordings", "dqpsk", "iq")

    def active(self):
        return any(self.keep_days.get(kind, 0) > 0 for kind in KINDS) or self.cap_bytes > 0


def _day_before(today, days):
    t = time.strptime(today, "%Y-%m-%d")
    return time.strftime("%Y-%m-%d", time.localtime(time.mktime(t) - days * 86400 + 12 * 3600))


def plan_auto(inventory, policy, today=None):
    """自動削除する [(kind, day)]。今日の分は消さない。

    1. 保存日数を超えた日: keep_days=N なら今日を含む直近 N 日を残す。
    2. 容量の上限: cap_kinds の合計が cap_bytes を超えている間、古い日から
       cap_kinds をまとめて消す(1で消えた分は差し引く)。
    """
    today = today or time.strftime("%Y-%m-%d")
    days = inventory.days()
    plan = []
    for kind in KINDS:
        keep = int(policy.keep_days.get(kind, 0) or 0)
        if keep <= 0:
            continue
        oldest_kept = _day_before(today, keep - 1)
        plan.extend((kind, day) for day in days
                    if day < oldest_kept and day < today and inventory.targets(kind, day))
    if policy.cap_bytes > 0:
        cap_kinds = [kind for kind in KINDS if kind in policy.cap_kinds]
        planned = set(plan)

        def remaining(kind, day):
            if (kind, day) in planned or (kind == "wav" and ("recordings", day) in planned):
                return 0
            size = inventory.usage(kind, day).bytes
            if kind == "recordings" and ("wav", day) in planned:
                size -= inventory.usage("wav", day).bytes
            return size

        counted = [k for k in cap_kinds if not (k == "wav" and "recordings" in cap_kinds)]
        total = sum(remaining(kind, day) for kind in counted for day in days)
        for day in sorted(days):
            if total <= policy.cap_bytes or day >= today:
                break
            for kind in counted:
                if (kind, day) in planned or not inventory.targets(kind, day):
                    continue
                total -= remaining(kind, day)
                plan.append((kind, day))
                planned.add((kind, day))
    return plan


# --- ごみ箱 ---------------------------------------------------------------------

class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]


_FO_DELETE = 0x3
# 確認・進捗・エラーの画面は出さずにごみ箱へ。ごみ箱に入らない大きさで「完全に削除」に
# なってしまう場合だけは Windows が確認を出す(FOF_WANTNUKEWARNING)。
_FLAGS = 0x0004 | 0x0010 | 0x0040 | 0x0400 | 0x4000   # SILENT|NOCONFIRMATION|ALLOWUNDO|NOERRORUI|WANTNUKEWARNING
_BATCH = 200


def _shell_recycle(paths):
    """SHFileOperationW でまとめてごみ箱へ。戻り値は Windows のエラーコード(0=成功)。"""
    if os.name != "nt":
        raise RuntimeError("ごみ箱への移動は Windows でのみ使えます")
    op = _SHFILEOPSTRUCTW()
    op.wFunc = _FO_DELETE
    op.pFrom = "\0".join(os.path.abspath(p) for p in paths) + "\0\0"
    op.fFlags = _FLAGS
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))


def move_to_trash(paths, recycle=None, progress=None):
    """paths をごみ箱へ移す。戻り値 (移せたパス, [(パス, 理由)])。

    既に無いパスは移せたものとして扱う。成否はまとめて実行したあと、残っているかで判定する
    (SHFileOperation は失敗したファイルを教えてくれないため)。"""
    if recycle is None:
        recycle = _shell_recycle
    moved = [p for p in paths if not os.path.lexists(p)]
    errors = []
    paths = [p for p in paths if os.path.lexists(p)]
    for start in range(0, len(paths), _BATCH):
        chunk = paths[start:start + _BATCH]
        code = recycle(chunk)
        for path in chunk:
            if os.path.lexists(path):
                errors.append((path, f"移動できませんでした（使用中の可能性・コード {code}）"))
            else:
                moved.append(path)
        if progress is not None:
            progress(min(start + _BATCH, len(paths)), len(paths))
    return moved, errors


def remove_empty_day_dirs(layout, days):
    """中身を1つずつ移したあとに残る空の日付フォルダを片づける。"""
    for root in (layout.raw, layout.edu, layout.rec):
        for day in days:
            path = os.path.join(root, day)
            try:
                os.rmdir(path)
            except OSError:
                pass


def clean(layout, selection, recycle=None, progress=None, now=None):
    """選んだ (kind, day) をごみ箱へ。

    戻り値 dict: moved(移したパス), errors([(パス, 理由)]), skipped(書き込み中で残した数),
    files(移したファイル数), bytes(移した容量)。"""
    inventory = Inventory(layout)
    targets, skipped = selection_paths(inventory, selection, now=now)
    moved, errors = move_to_trash([path for path, _, _ in targets], recycle=recycle, progress=progress)
    remove_empty_day_dirs(layout, {day for _, day in selection})
    done = set(moved)
    return {"moved": moved, "errors": errors, "skipped": skipped,
            "files": sum(n for path, _, n in targets if path in done),
            "bytes": sum(size for path, size, _ in targets if path in done)}

def format_bytes(n):
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{n} B"


# --- the inventory scan in C --------------------------------------------------------------------------------------
# native_ui/src/data_inventory.c (via core.ui.watch_logic) lists the data folders with FindFirstFileEx and keeps only the
# sums of each deletion unit; ``ReferenceInventory`` is the Python above, kept for the tests that compare the two.
ReferenceInventory = Inventory
try:
    from core.ui import watch_logic as _native
    if _native.inventory_available():
        Inventory = _native.native_inventory_class()
except ImportError:
    pass
