# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""ゲイン比較: 受信を続けたままゲイン設定を順に切り替え、設定ごとの受信の良さを比べる。

音切れは受信の弱さで決まっていた(2026-10-11: 10 dB 未満の交信が約7割、欠落 14〜26%)。
ゲインと AGC の設定で弱い局の取りこぼしが減るかを、実際の交信で測る。

  切り替え  候補を dwell 秒ずつ、rounds 周(時間帯による交信の偏りを均すため交互に)。
            切り替え直後の SETTLE_SEC は数えない。
  交信の質  利用監視のログ(受信レベル dB・CRC%)と、録音の edu(フレームと欠落スロット数)。
            交信がその設定の区間に収まったものだけを数える。
  雑音      スペクトルの中央値(dBFS)。ゲインを上げると上がる。
  同じ局    複数の設定で受信できた無線機(CSM)は、局ごとの欠落率の差の中央値も出す
            (局の強さの違いに左右されにくい)。
"""
import csv
import glob
import json
import os
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path

SETTLE_SEC = 10.0
FLOOR_SAMPLE_SEC = 5.0
MIN_FRAMES = 10
MATCH_SEC = 3.0
WEAK_DB = 10.0


@dataclass(frozen=True)
class GainSetting:
    auto: bool
    gain_db: float = 0.0

    @property
    def label(self):
        return "自動（AGC）" if self.auto else f"手動 {self.gain_db:g} dB"

    @classmethod
    def parse(cls, text):
        """"自動" / "auto" / a number in dB."""
        text = text.strip()
        if text.lower() in ("auto", "agc") or text.startswith("自動"):
            return cls(True)
        return cls(False, float(text.replace("dB", "").strip()))


def schedule(settings, dwell_sec, rounds):
    """[(setting, dwell)] — every setting once per round, in order."""
    return [(setting, float(dwell_sec)) for _ in range(int(rounds)) for setting in settings]


@dataclass
class Window:
    setting: GainSetting
    start: float          # wall time the measurement starts (after settling)
    end: float
    floors: list = field(default_factory=list)


class GainCompareRun:
    """Steps through the schedule; the caller applies the setting ``tick`` returns."""

    def __init__(self, settings, dwell_sec, rounds):
        self.steps = schedule(settings, dwell_sec, rounds)
        self.index = -1
        self.step_until = None
        self.windows = []
        self.floor_at = 0.0
        self.started_wall = None

    @property
    def finished(self):
        return self.index >= len(self.steps)

    @property
    def current(self):
        return self.steps[self.index][0] if 0 <= self.index < len(self.steps) else None

    def remaining(self, now):
        if self.finished or self.step_until is None:
            return 0.0
        rest = sum(dwell for _, dwell in self.steps[self.index + 1:])
        return max(0.0, self.step_until - now) + rest

    def tick(self, now, wall=None, floor_db=None):
        """The setting to apply now (only when it changes), else None."""
        wall = time.time() if wall is None else wall
        if self.finished:
            return None
        if self.step_until is None or now >= self.step_until:
            if self.windows:
                self.windows[-1].end = wall
            self.index += 1
            if self.finished:
                return None
            setting, dwell = self.steps[self.index]
            self.step_until = now + dwell
            if self.started_wall is None:
                self.started_wall = wall
            self.windows.append(Window(setting, wall + SETTLE_SEC, wall + dwell))
            return setting
        if floor_db is not None and now - self.floor_at >= FLOOR_SAMPLE_SEC and self.windows \
                and wall >= self.windows[-1].start:
            self.floor_at = now
            self.windows[-1].floors.append(float(floor_db))
        return None

    def stop(self, wall=None):
        if self.windows and not self.finished:
            self.windows[-1].end = time.time() if wall is None else wall
        self.index = len(self.steps)


# --- analysis -------------------------------------------------------------------

@dataclass
class CallQuality:
    started: float
    csm: str
    level_db: float | None
    crc: float | None
    frames: int
    missed: int

    @property
    def loss(self):
        return self.missed / (self.frames + self.missed) if self.frames + self.missed else 0.0


def _usage_calls(log_dir, since, until):
    rows = []
    day = since - 86400
    while day <= until + 86400:
        path = Path(log_dir) / f"usage_{time.strftime('%Y-%m-%d', time.localtime(day))}.csv"
        day += 86400
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                reader = list(csv.reader(handle))
        except OSError:
            continue
        for row in reader[1:]:
            if len(row) < 11:
                continue
            try:
                started = time.mktime(time.strptime(row[0], "%Y-%m-%d %H:%M:%S"))
                seconds = float(row[1])
                hz = round(float(row[3]) * 1e6) if row[3] else None
            except ValueError:
                continue
            if since <= started <= until:
                level = _float(row, 12)
                crc = _float(row, 13)
                rows.append((started, seconds, hz, row[4], level, crc))
    return rows


def _float(row, index):
    try:
        return float(row[index])
    except (IndexError, ValueError):
        return None


def _edu_files(edu_dir, since, until):
    """{(start wall, Hz): (frames, missed)} for recordings that started in [since, until]."""
    result = {}
    days = {time.strftime("%Y-%m-%d", time.localtime(t)) for t in (since, until)}
    for day in days:
        for path in glob.glob(os.path.join(edu_dir, day, "*.jsonl")):
            name = os.path.basename(path)
            parts = name.split("_")
            try:
                started = time.mktime(time.strptime(name[:15], "%Y%m%d_%H%M%S"))
                hz = int(parts[4])
            except (ValueError, IndexError):
                continue
            if not since - MATCH_SEC <= started <= until + MATCH_SEC:
                continue
            frames = missed = 0
            try:
                with open(path, encoding="utf-8") as handle:
                    for line in handle:
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            continue
                        if entry.get("type") == "frame":
                            frames += 1
                            missed += int(entry.get("missed", 0) or 0)
            except OSError:
                continue
            result[(started, hz)] = (frames, missed)
    return result


def collect_calls(data_dir, windows):
    """{setting label: [CallQuality]} for calls that fit inside a window."""
    if not windows:
        return {}
    since = min(window.start for window in windows)
    until = max(window.end for window in windows)
    usage = _usage_calls(Path(data_dir) / "monitor", since, until)
    edu_by_hz = {}
    for (started, hz), counts in _edu_files(str(Path(data_dir) / "edu"), since, until).items():
        edu_by_hz.setdefault(hz, []).append((started, counts))
    by_setting = {}
    for started, seconds, hz, csm, level, crc in usage:
        if not csm or hz is None:
            continue
        window = next((w for w in windows if w.start <= started and started + seconds <= w.end), None)
        if window is None:
            continue
        candidates = [entry for h in (hz - 1, hz, hz + 1) for entry in edu_by_hz.get(h, ())]
        match = next((counts for t, counts in candidates if abs(t - started) <= MATCH_SEC), None)
        if match is None or match[0] < MIN_FRAMES:
            continue
        by_setting.setdefault(window.setting.label, []).append(
            CallQuality(started, csm, level, crc, match[0], match[1]))
    return by_setting


def _median(values):
    values = [value for value in values if value is not None]
    return statistics.median(values) if values else None


def _mean(values):
    values = [value for value in values if value is not None]
    return statistics.mean(values) if values else None


@dataclass
class SettingResult:
    label: str
    calls: int
    level_db: float | None
    loss_median: float | None
    loss_mean: float | None
    crc_mean: float | None
    weak_share: float | None
    floor_dbfs: float | None
    paired_csms: int = 0
    paired_loss_diff: float | None = None   # median over shared stations of (this − first setting)


def analyze(data_dir, windows):
    calls = collect_calls(data_dir, windows)
    labels = list(dict.fromkeys(window.setting.label for window in windows))
    floors = {label: [f for w in windows if w.setting.label == label for f in w.floors] for label in labels}
    results = []
    for label in labels:
        group = calls.get(label, [])
        levels = [c.level_db for c in group if c.level_db is not None]
        results.append(SettingResult(
            label, len(group), _median(levels), _median([c.loss for c in group]), _mean([c.loss for c in group]),
            _mean([c.crc for c in group]),
            sum(1 for level in levels if level < WEAK_DB) / len(levels) if levels else None,
            _mean(floors[label])))
    if results:
        base = labels[0]
        per_station = {}
        for label, group in calls.items():
            for call in group:
                per_station.setdefault(call.csm, {}).setdefault(label, []).append(call.loss)
        for result in results[1:]:
            diffs = [statistics.median(by[result.label]) - statistics.median(by[base])
                     for by in per_station.values() if base in by and result.label in by]
            result.paired_csms = len(diffs)
            result.paired_loss_diff = statistics.median(diffs) if diffs else None
    return results


def save_results(folder, windows, results):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = folder / f"gain_compare_{stamp}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("設定", "交信", "受信レベル中央値(dB)", "欠落率中央値(%)", "欠落率平均(%)", "CRC平均(%)",
                         "10dB未満の割合(%)", "雑音フロア(dBFS)", "同じ局の数", "同じ局での欠落率の差(ポイント)"))
        for r in results:
            writer.writerow((r.label, r.calls, _fmt(r.level_db), _fmt(r.loss_median, 100), _fmt(r.loss_mean, 100),
                             _fmt(r.crc_mean), _fmt(r.weak_share, 100), _fmt(r.floor_dbfs), r.paired_csms,
                             _fmt(r.paired_loss_diff, 100)))
        writer.writerow(())
        writer.writerow(("区間", "設定", "開始", "終了"))
        for w in windows:
            writer.writerow(("", w.setting.label, time.strftime("%H:%M:%S", time.localtime(w.start)),
                             time.strftime("%H:%M:%S", time.localtime(w.end))))
    return path


# --- the window's texts (GainCompareDialog and the native window) -------------------
DEFAULT_CANDIDATES = "自動, 20, 30, 40, 49"
INTRO = ("受信を続けたまま、ゲイン設定を順に切り替えて、設定ごとの受信の良さ（受信レベル・欠落率・CRC）を比べます。"
         "交信の多い時間帯に、合計30分〜1時間ほど実行してください。この窓を閉じても続け、終わると元の設定に戻します。")
CANDIDATES_TIP = "「自動」（SDRのAGC）と、手動ゲインの dB 値をカンマ区切りで。\nRTL-SDR は近い段階（0〜49.6 dB）に合わせます。"
DWELL_TIP = "1つの設定を続ける時間です。切り替え直後の10秒は数えません。"
ROUNDS_TIP = "候補を何周するかです。時間帯による交信の偏りを均すため、2周以上をおすすめします。"
DWELL_RANGE, ROUNDS_RANGE = (1, 60), (1, 10)
HEADERS = ("設定", "交信", "受信レベル\n中央値", "欠落率\n中央値", "欠落率\n平均", "CRC\n平均", "10dB未満", "雑音フロア",
           "同じ局での\n欠落率の差")
TABLE_TIP = ("欠落率: 交信中に受信できなかったフレームの割合（小さいほど良い）。\n"
             "同じ局での欠落率の差: 複数の設定で受信できた局について、1つ目の設定との差の中央値"
             "（マイナスなら1つ目より良い）。局の強さの違いに左右されにくい値です。")
MIN_CALLS = 5


def parse_settings(text):
    """The candidates field → distinct settings (ValueError on a bad entry)."""
    values = [GainSetting.parse(part) for part in str(text).replace("、", ",").split(",") if part.strip()]
    return list(dict.fromkeys(values))


def total_text(text, dwell_min, rounds):
    try:
        count = len(parse_settings(text))
    except ValueError:
        return "設定の書き方が正しくありません（例: 自動, 20, 30, 40）"
    return f"{count} 設定 × {dwell_min} 分 × {rounds} 周 = 約 {count * dwell_min * rounds} 分"


def check_start(text):
    """The settings to compare, or ValueError with the reason shown to the user."""
    try:
        settings = parse_settings(text)
    except ValueError:
        raise ValueError("比べる設定は「自動」か dB の数値をカンマ区切りで入れてください。") from None
    if len(settings) < 2:
        raise ValueError("比べる設定を2つ以上入れてください。")
    return settings


def progress_text(run, now):
    return f"{run.index + 1}/{len(run.steps)}: {run.current.label}（残り 約{run.remaining(now) / 60:.0f} 分）"


def best_index(results):
    """Row with the smallest median loss among settings with enough calls, or None."""
    rows = [(r.loss_median, i) for i, r in enumerate(results) if r.loss_median is not None and r.calls >= MIN_CALLS]
    return min(rows)[1] if rows else None


def result_rows(results):
    def pct(value):
        return "—" if value is None else f"{value * 100:.1f}%"

    def num(value, unit):
        return "—" if value is None else f"{value:.1f}{unit}"
    return [[r.label, str(r.calls), num(r.level_db, " dB"), pct(r.loss_median), pct(r.loss_mean), num(r.crc_mean, "%"),
             pct(r.weak_share), num(r.floor_dbfs, " dBFS"),
             "基準" if row == 0 else (f"{r.paired_loss_diff * 100:+.1f} pt（{r.paired_csms}局）"
                                    if r.paired_loss_diff is not None else "—")]
            for row, r in enumerate(results)]


def summary_text(message, results, path):
    text = f"{message} 結果: {path}" if path else message
    best = best_index(results)
    if best is not None:
        text += f"\n欠落率がいちばん小さかったのは「{results[best].label}」です（緑の行）。"
    few = [r.label for r in results if r.calls < MIN_CALLS]
    if few:
        text += f"\n交信が5件未満の設定（{', '.join(few)}）は参考程度です。交信の多い時間帯にもう一度試してください。"
    return text


def spectrum_floor_db(state):
    """Median of the wideband spectrum (dBFS) of an aggregator spectrum state, or None."""
    if not state:
        return None
    try:
        import numpy as np
        from core.rf.spectrum import decode
        db, _, _ = decode(state)
        return float(np.median(db))
    except ValueError:
        return None


def _fmt(value, scale=1.0):
    return "" if value is None else f"{value * scale:.1f}"
