# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""録音ごとの受信レベル(雑音より何 dB 高いか)を利用監視の通話記録から引く。

利用監視(app/usage_monitor.py)は通話ごとに、スペクトルから測ったその ch の
雑音床からの高さの平均を monitor/usage_<日付>.csv の「受信レベル(dB)」列に残す。
録音(raw/<日付>/<開始>_chNN_<Hz>_*.t98raw)はその通話の最初の音声で始まるので、
周波数が同じで、開始時刻が通話の [開始 - 3 s, 終了 + 3 s] に入る通話のうち開始が
最も近いものを当てる(usage_monitor.find_recording の逆向き)。

CSV は日ごとに (サイズ, 更新時刻) で覚え、変わった日だけ読み直す(記録確認ツールの
背景スレッドから呼ばれるのでロックで守る)。通話の記録は通話の終わりに書かれるので、
受信中の録音にはまだ値がない(None)。
"""
import bisect
import csv
import os
import re
import threading
import time

MATCH_SEC = 3.0
# 通話記録の更新確認(stat)は日ごとにこの間隔まで省く。一覧 1 回(1〜数万件)の引き当て中は
# 記録が書き換わっても気にしない(次の一覧更新か、refresh() で拾う)。
STAT_INTERVAL_SEC = 2.0
LEVEL_COLUMN = "受信レベル(dB)"
_NAME = re.compile(r"(\d{8})_(\d{6})_(\d{6})_ch\d+_(\d{6,10})_")
_NAME_DAYS = {}   # 日 -> 0 時の epoch(recording_key 用。日数ぶんしか増えない)


def recording_key(path):
    """(開始の epoch 秒, 周波数 Hz) を録音ファイル名から。読めなければ None。"""
    match = _NAME.search(os.path.basename(path))
    if not match:
        return None
    day, clock, micro, hz = match.groups()
    try:
        started = _parse_clock(f"{day[0:4]}-{day[4:6]}-{day[6:8]} {clock[0:2]}:{clock[2:4]}:{clock[4:6]}",
                               _NAME_DAYS) + int(micro) / 1e6
    except (ValueError, OverflowError):
        return None
    return started, int(hz)


def _parse_clock(text, cache):
    """"YYYY-MM-DD HH:MM:SS"(ローカル時刻)→ epoch 秒。time.mktime(time.strptime(...)) と同じ値を、
    strptime を使わずに求める(8 万行で 1.4 秒かかっていた)。日ごとの 0 時の epoch を cache に持ち、
    同じ日の行は時・分・秒の足し算で済ませる。夏時間などで日の長さが 24 時間でない日は mktime で求める。
    書式が違えば ValueError。"""
    if len(text) != 19 or text[4] != "-" or text[7] != "-" or text[10] != " " or text[13] != ":" or text[16] != ":":
        raise ValueError(text)
    day = text[:10]
    entry = cache.get(day)
    if entry is None:
        year, month, mday = int(text[0:4]), int(text[5:7]), int(text[8:10])
        midnight = time.mktime((year, month, mday, 0, 0, 0, 0, 0, -1))
        following = time.mktime((year, month, mday + 1, 0, 0, 0, 0, 0, -1))   # 月末は mktime が繰り上げる
        entry = cache[day] = (midnight, following - midnight == 86400.0)
    midnight, plain = entry
    hour, minute, second = int(text[11:13]), int(text[14:16]), int(text[17:19])
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 61):
        raise ValueError(text)
    if plain:
        return midnight + hour * 3600 + minute * 60 + second
    return time.mktime((int(text[0:4]), int(text[5:7]), int(text[8:10]), hour, minute, second, 0, 0, -1))


def parse_usage_log(path):
    """{周波数 Hz: [(開始, 終了, レベル dB), ...] 開始順}。レベルの無い行は除く。"""
    calls = {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream)
            header = next(rows, None)
            if not header or LEVEL_COLUMN not in header:
                return calls
            level_at = header.index(LEVEL_COLUMN)
            days = {}
            for row in rows:
                try:
                    started = _parse_clock(row[0], days)
                    seconds = float(row[1])
                    hz = int(round(float(row[3]) * 1e6))
                    level = float(row[level_at])
                except (ValueError, IndexError):
                    continue
                calls.setdefault(hz, []).append((started, started + max(0.0, seconds), level))
    except OSError:
        return {}
    for entries in calls.values():
        entries.sort()
    return calls


class ReceptionLevels:
    """level_db(録音パス) -> 受信レベル (dB) or None。"""

    def __init__(self, data_dir):
        self.monitor_dir = os.path.join(data_dir, "monitor")
        self._days = {}   # "YYYY-MM-DD" -> ((size, mtime_ns), calls)
        self._checked = {}   # "YYYY-MM-DD" -> 最後に stat した時刻(time.monotonic)
        self._lock = threading.Lock()

    def refresh(self):
        """通話記録の更新確認を次の引き当てで必ずやり直す(一覧の更新の頭で呼ぶ)。"""
        with self._lock:
            self._checked.clear()

    def _calls(self, day):
        now = time.monotonic()
        with self._lock:
            cached = self._days.get(day)
            if cached and now - self._checked.get(day, -1e9) < STAT_INTERVAL_SEC:
                return cached[1]
        path = os.path.join(self.monitor_dir, f"usage_{day}.csv")
        try:
            stat = os.stat(path)
            stamp = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            with self._lock:
                self._days.pop(day, None)
            return {}
        with self._lock:
            cached = self._days.get(day)
            if cached and cached[0] == stamp:
                self._checked[day] = now
                return cached[1]
        calls = parse_usage_log(path)
        with self._lock:
            self._days[day] = (stamp, calls)
            self._checked[day] = now
        return calls

    def level_db(self, path):
        key = recording_key(path)
        if key is None:
            return None
        started, hz = key
        best = None
        # 日付をまたぐ通話は前日の記録に載る
        days = {time.strftime("%Y-%m-%d", time.localtime(moment)) for moment in (started, started - MATCH_SEC - 600)}
        for day in days:
            entries = self._calls(day).get(hz)
            if not entries:
                continue
            index = bisect.bisect_right(entries, (started + MATCH_SEC, float("inf"), float("inf")))
            for call_start, call_end, level in reversed(entries[max(0, index - 50):index]):
                if call_start - MATCH_SEC <= started <= call_end + MATCH_SEC:
                    distance = abs(started - call_start)
                    if best is None or distance < best[0]:
                        best = (distance, level)
                elif call_end + MATCH_SEC < started - 600:
                    break
        return best[1] if best else None
