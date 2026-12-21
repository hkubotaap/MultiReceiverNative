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
"""処理状況モニタ: 受信が今ちゃんと取れているかを、結果と原因の両方から見る(画面は持たない)。

目的は「処理が重くないか」ではなく、「受信品質が下がっていないか、下がっているなら PC 側か電波側か」
に答えること。PC 全体の CPU や 10 秒平均の RF 処理量が正常でも、受信の主処理(1 コア)が張り付いて
通話のバーストが欠けることがある(2026-11-17: 裏の AI 学習中、モニタは正常のまま全通話の欠落が
0.1 → 0.9 に増えた)。そこで次の 2 種類を並べる。

  結果       受信品質        通話のバーストの欠落率(直近5分、全チャンネル)。実際に聞こえる・復号できる品質。
  原因の兆候 RF受信部の余裕  受信の主処理の CPU(1 コア=100%)・音声の遅着・SDR のあふれ。
  判定       結果が悪いとき、原因の兆候があれば「PC 側の負荷」、なければ「電波側」と書く。
             兆候がないことは PC 負荷でない証明ではない(測っていない要因はある)ので断定しない。

以下は従来の項目:
  RF処理   RF受信部がSDRのサンプルを実時間で処理できているか。スペクトル表示の状態に
           載る「処理したサンプル数」(core/rf/spectrum.py)の増え方をサンプルレートと比べる。
           100% を下回るぶんは、SDR側であふれて捨てられたか処理が遅れている。
  音声     音声サービスの欠落ログ(core/audio/health_log.py)の新しい行: 処理の遅れによる
           音切れ(dry_late)・遅着(late_gaps)・サウンド出力の不足(under)・キューあふれ(trim)。
  CPU      プロセスごとの CPU(1 コア = 100%)と PC 全体の使用率。
  画面     GUI の更新タイマーの遅れ(画面の処理が重いと音声以外の表示が止まる)。

GUI が有効にしている間だけ計算する。RF受信部のサンプル数の数え上げは常に動くが、
1 回の処理ごとに整数を 1 回足すだけ。
"""
import json
import re
import tempfile
import time
from pathlib import Path
from collections import deque
from dataclasses import dataclass, field

from core.audio.health_log import LOG_PATH, CpuSampler

RF_WINDOW_SEC = 10.0        # 処理速度を測る区間(短いと処理単位 50 ms のゆらぎが乗る)
RF_WARN, RF_BAD = 0.98, 0.95
AUDIO_WINDOW_SEC = 60.0
CPU_INTERVAL_SEC = 2.0
CPU_WARN, CPU_BAD = 85.0, 95.0
GUI_WARN_SEC, GUI_BAD_SEC = 0.5, 2.0
HISTORY_SEC = 600
BAD_HOLD_SEC = 10.0         # 「処理落ち」の通知は、悪い状態がこの時間続いてから
# 受信品質(欠落率) と RF受信部の余裕。閾値は 2026-11-17 の実測(朝の正常 9〜14%、悪化時 30〜47%、
# 受信の主処理が 60% 未満の間は遅着ほぼ 0、60% 以上で増える)からの暫定値。運用で見直す。
QUALITY_WINDOW_SEC = 300.0
QUALITY_MIN_BURSTS = 100    # 80 ms × 100 = 約8秒ぶん(これ未満は判定しない)
QUALITY_WARN, QUALITY_BAD = 0.20, 0.35
QUALITY_BAD_HOLD_SEC = 60.0
BACKEND_WARN, BACKEND_BAD = 70.0, 90.0   # 受信の主処理の CPU(1 コア=100%)
LATE_WARN, LATE_BAD = 10, 30             # 直近1分の遅着(late_gaps)
OVERFLOW_WINDOW_SEC = 60.0

OK, WARN, BAD, NONE = "ok", "warn", "bad", "none"
_RANK = {NONE: 0, OK: 1, WARN: 2, BAD: 3}


@dataclass
class Item:
    level: str
    value: str
    detail: str = ""
    word: str = ""      # 画面のランプに出す言葉(空なら 正常/注意/処理落ち)


@dataclass
class Snapshot:
    rf: Item
    audio: Item
    cpu: Item
    gui: Item
    rf_ratio: float | None = None
    cpu_total: float | None = None
    cpu_roles: dict = field(default_factory=dict)
    quality: Item | None = None
    load: Item | None = None
    diagnosis: str = ""

    @property
    def level(self):
        items = (self.rf, self.audio, self.cpu, self.gui, self.quality, self.load)
        return max((item.level for item in items if item is not None), key=_RANK.get)


class RfRate:
    """処理したサンプル数の増え方 ÷ サンプルレート。"""

    def __init__(self):
        self.points = deque()
        self.reset()

    def reset(self):
        self.points.clear()
        self.lost_sec = 0.0
        self._lost_before = 0.0
        self._origin = None
        # SDR driver overflows since monitoring began (None: the backend does not count them).
        self.overflows = None
        self._ovf_before = 0
        self._ovf_origin = self._ovf_last = None
        self.ovf_points = deque()      # (time, overflows since monitoring began)

    def _run_lost(self):
        """Seconds of signal that never arrived since this run's first point (jitter-free)."""
        if self._origin is None or not self.points:
            return 0.0
        (t0, c0, rate), (t1, c1, _) = self._origin, self.points[-1]
        shortfall = (t1 - t0) - (c1 - c0) / rate
        return shortfall if shortfall > 0.2 else 0.0   # below one processing chunk = timing noise

    def feed(self, state):
        try:
            count, at, rate = int(state["count"]), float(state["t"]), float(state["rate"])
        except (KeyError, TypeError, ValueError):
            return
        if rate <= 0:
            return
        if self.points:
            last_at, last_count, last_rate = self.points[-1]
            if at <= last_at:
                return
            if count < last_count or rate != last_rate:   # the backend restarted or changed rate
                self.points.clear()
                self._lost_before += self._run_lost()
                self._origin = None
                if self._ovf_origin is not None:
                    self._ovf_before += self._ovf_last - self._ovf_origin
                self._ovf_origin = self._ovf_last = None
        if self._origin is None:
            self._origin = (at, count, rate)
        ovf = state.get("ovf")
        if type(ovf) is int and ovf >= 0:
            if self._ovf_origin is None or ovf < self._ovf_last:
                if self._ovf_origin is not None:
                    self._ovf_before += self._ovf_last - self._ovf_origin
                self._ovf_origin = ovf
            self._ovf_last = ovf
            self.overflows = self._ovf_before + ovf - self._ovf_origin
            self.ovf_points.append((at, self.overflows))
            while self.ovf_points and at - self.ovf_points[0][0] > OVERFLOW_WINDOW_SEC:
                self.ovf_points.popleft()
        self.points.append((at, count, rate))
        # Net shortfall since the run began: per-step sums kept only the positive
        # half of the 50 ms timing jitter and grew by seconds a minute (2026-10-11).
        self.lost_sec = self._lost_before + self._run_lost()
        while self.points and at - self.points[0][0] > RF_WINDOW_SEC:
            self.points.popleft()

    def recent_overflows(self):
        """SDR driver overflows during the last OVERFLOW_WINDOW_SEC (0 when not counted)."""
        if len(self.ovf_points) < 2:
            return 0
        return max(0, self.ovf_points[-1][1] - self.ovf_points[0][1])

    def overflow_text(self):
        """「・SDRあふれ N回」: where the lost samples went (empty when not counted)."""
        if self.overflows is None:
            return ""
        text = f"・SDRあふれ {self.overflows}回"
        if self.lost_sec > 0 and not self.overflows:
            text += "（あふれなしの欠落: USB・ドングル側）"
        return text

    def ratio(self):
        if len(self.points) < 2:
            return None
        (t0, c0, rate), (t1, c1, _) = self.points[0], self.points[-1]
        if t1 - t0 < RF_WINDOW_SEC / 2:
            return None
        return (c1 - c0) / ((t1 - t0) * rate)


_FIELD = re.compile(r"(dry_late|dry_rf|late_gaps|under|trim)=(\d+)")


class AudioHealthTail:
    """音声サービスの欠落ログに、有効にしてから追記された行を読む。"""

    def __init__(self, path=LOG_PATH):
        self.path = path
        self.offset = None
        self.events = deque()   # (monotonic, {field: count}, line)
        self.received = 0       # lines ever read (the window shows the ones it has not shown)

    def start(self):
        try:
            self.offset = self.path.stat().st_size
        except OSError:
            self.offset = 0

    def poll(self, now):
        if self.offset is None:
            self.start()
        try:
            size = self.path.stat().st_size
            if size < self.offset:        # rotated
                self.offset = 0
            if size > self.offset:
                with self.path.open("rb") as handle:
                    handle.seek(self.offset)
                    chunk = handle.read(size - self.offset)
                end = chunk.rfind(b"\n") + 1
                self.offset += end
                for line in chunk[:end].decode("utf-8", errors="replace").splitlines():
                    counts = {name: int(value) for name, value in _FIELD.findall(line)}
                    if counts:
                        self.events.append((now, counts, line.strip()))
                        self.received += 1
        except OSError:
            pass
        while self.events and now - self.events[0][0] > HISTORY_SEC:
            self.events.popleft()

    def totals(self, now, window=AUDIO_WINDOW_SEC):
        totals = {}
        for at, counts, _ in self.events:
            if now - at <= window:
                for name, value in counts.items():
                    totals[name] = totals.get(name, 0) + value
        return totals


class GuiLag:
    def __init__(self, interval):
        self.interval = interval
        self.last = None
        self.lags = deque()

    def tick(self, now):
        if self.last is not None:
            self.lags.append((now, max(0.0, now - self.last - self.interval)))
        self.last = now
        while self.lags and now - self.lags[0][0] > RF_WINDOW_SEC:
            self.lags.popleft()

    def worst(self):
        return max((lag for _, lag in self.lags), default=0.0)


PROCESS_LABELS = {"backend": "RF受信部", "protocol": "プロトコル処理", "audio": "音声", "secret": "秘話"}
BLOCK_LABELS = {
    "sync_correlator": "同期検出", "spectrum": "スペクトル", "freq_error": "周波数ずれ監視",
    "level_meter": "入力レベル計", "dqpsk_scan": "DQPSK全ch監視", "dqpsk_rtcm": "DQPSK受信・保存",
    "protocol_loop": "フレーム処理", "audio_loop": "音声処理"}
STALL_EVENT_MS = 300.0      # これより長い停止を「一時停止の記録」に残す
STREAM_GAP_MS = 500.0       # スペクトルが呼ばれない時間: RF のデータの流れ自体が止まった
FRAME_DELAY_MS = 500.0
BREAKDOWN_WINDOW_SEC = 10.0


def block_label(name):
    return BLOCK_LABELS.get(name, name)


def top_blocks(blocks):
    """The blocks themselves, without their inner stages: "rf.*" (core/rf) times parts of
    the chanbank block, inclusive and summed over both demod chains, so it never names a stall."""
    return {name: block for name, block in (blocks or {}).items() if "." not in name}


STALL_LOG_PATH = Path(tempfile.gettempdir()) / "std-t98-stalls.log"


class StallBreakdown:
    """各サービスの stall_probe の報告(1秒ごと)から、直近の最大値と停止の記録を作る。

    停止の記録は STALL_LOG_PATH にも、元の報告(JSON)と一緒に追記する(原因を後から調べるため)。"""

    def __init__(self, log_path=STALL_LOG_PATH):
        self.log_path = log_path
        self.reports = {}        # process -> deque[(received, report)]
        self.seen = {}           # process -> received time of the last report taken in
        self.events = deque()    # (wall time, text)
        self.received = 0
        self.minute = {}         # process -> maxima since the last summary line
        self.summary_at = None

    def reset(self):
        self.reports.clear()
        self.seen.clear()

    def feed(self, now, timing):
        for process, (received, report) in (timing or {}).items():
            if self.seen.get(process) == received:
                continue
            self.seen[process] = received
            entries = self.reports.setdefault(process, deque())
            entries.append((now, report))
            while entries and now - entries[0][0] > BREAKDOWN_WINDOW_SEC:
                entries.popleft()
            self._accumulate(process, report)
            text = self._event_text(process, report)
            if text:
                self.events.append((time.time(), text))
                self.received += 1
                self._append_log(text, process, report)
                while len(self.events) > 200:
                    self.events.popleft()

    def _accumulate(self, process, report):
        entry = self.minute.setdefault(process, {"lag": 0.0, "gc": 0.0, "slowest": ("", 0.0), "delay": 0.0,
                                                 "gap": 0.0, "reports": 0, "busy": {}})
        entry["reports"] += 1
        entry["lag"] = max(entry["lag"], float(report.get("lag_ms", 0)))
        entry["gc"] = max(entry["gc"], float(report.get("gc_ms", 0)))
        blocks = report.get("blocks") or {}
        for name, block in top_blocks(blocks).items():
            if float(block.get("max_ms", 0)) > entry["slowest"][1]:
                entry["slowest"] = (name, float(block.get("max_ms", 0)))
        # Every block's and stage's time, summed over the minute: written each minute,
        # stalled or not, so the busy parts can be told apart without the stall bias.
        for name, block in blocks.items():
            busy = entry["busy"].setdefault(name, [0, 0.0, 0.0])
            busy[0] += int(block.get("calls", 0))
            busy[1] += float(block.get("busy_ms", 0))
            busy[2] = max(busy[2], float(block.get("max_ms", 0)))
        entry["gap"] = max(entry["gap"], float((blocks.get("spectrum") or {}).get("gap_ms", 0)))
        entry["delay"] = max(entry["delay"], float((report.get("extra") or {}).get("frame_delay_ms", 0)))
        extra = report.get("extra") or {}
        if "sdr_ring_ms" in extra:         # the SDR's sample ring (core/rf/sdr_source.py): backlog and overflows
            entry["ring"] = max(entry.get("ring", 0.0), float(extra["sdr_ring_ms"]))
            entry["overflows"] = max(entry.get("overflows", 0), int(extra.get("sdr_overflows", 0)))

    def summary(self, now, extra=""):
        """One line per minute with the maxima of every process (written to the log), so the
        log also shows that measuring works when nothing stalled."""
        if self.summary_at is None:
            self.summary_at = now
            return None
        if now - self.summary_at < 60 or not self.minute:
            return None
        self.summary_at = now
        parts = []
        for process in ("backend", "protocol", "audio", "secret"):
            entry = self.minute.get(process)
            if not entry:
                continue
            text = f"{PROCESS_LABELS.get(process, process)} 停止{entry['lag']:.0f}ms GC{entry['gc']:.0f}ms"
            if entry["slowest"][0]:
                text += f" 最長{block_label(entry['slowest'][0])}{entry['slowest'][1]:.0f}ms"
            if process == "backend":
                text += f" 途切れ{entry['gap']:.0f}ms"
                if "ring" in entry:
                    text += f" リング待ち{entry['ring']:.0f}ms あふれ累計{entry['overflows']}"
            if process == "protocol":
                text += f" フレーム遅れ{entry['delay']:.0f}ms"
            parts.append(text + f"（報告{entry['reports']}）")
        busy = {process: {name: {"calls": b[0], "busy_ms": round(b[1], 1), "max_ms": round(b[2], 1)}
                          for name, b in sorted(entry["busy"].items(), key=lambda item: -item[1][1])}
                for process, entry in self.minute.items() if entry.get("busy")}
        reports = {process: entry["reports"] for process, entry in self.minute.items()}
        self.minute = {}
        line = "1分間の最大: " + " / ".join(parts) + (f" / {extra}" if extra else "")
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        self._write(f"{stamp} {line}\n" + "".join(
            f"    {process} busy {json.dumps({'reports': reports[process], 'blocks': blocks}, ensure_ascii=False, separators=(',', ':'))}\n"
            for process, blocks in busy.items()))
        return line

    def _append_log(self, text, process, report):
        self._write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
                    f"    {process} {json.dumps(report, ensure_ascii=False, separators=(',', ':'))}\n")

    def _write(self, text):
        if self.log_path is None:
            return
        try:
            if self.log_path.exists() and self.log_path.stat().st_size > 5 * 1024 * 1024:
                self.log_path.replace(self.log_path.with_name(self.log_path.name + ".1"))
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(text)
        except OSError:
            pass

    @staticmethod
    def _event_text(process, report):
        label = PROCESS_LABELS.get(process, process)
        lag = float(report.get("lag_ms", 0))
        blocks = report.get("blocks") or {}
        slowest = max(top_blocks(blocks).items(), key=lambda item: item[1].get("max_ms", 0), default=None)
        parts = []
        if lag >= STALL_EVENT_MS:
            cause = ""
            if slowest and slowest[1].get("max_ms", 0) >= lag * 0.5:
                cause = f"（1回の処理が長い: {block_label(slowest[0])} {slowest[1]['max_ms'] / 1000:.2f}秒）"
            elif float(report.get("gc_ms", 0)) >= lag * 0.5:
                cause = f"（ガベージコレクション {report['gc_ms'] / 1000:.2f}秒）"
            else:
                cause = "（計っている処理はどれも短い: ライブラリ内の処理・ディスク・OSによる停止の可能性）"
            parts.append(f"Pythonが {lag / 1000:.2f}秒 止まった{cause}")
        elif slowest and slowest[1].get("max_ms", 0) >= STALL_EVENT_MS:
            parts.append(f"{block_label(slowest[0])} の1回の処理が {slowest[1]['max_ms'] / 1000:.2f}秒")
        gap = (blocks.get("spectrum") or {}).get("gap_ms", 0)
        if process == "backend" and gap >= STREAM_GAP_MS and lag < gap * 0.5:
            parts.append(f"受信データの流れが {gap / 1000:.2f}秒 途切れた（Python以外: SDR・GNU Radio側）")
        delay = (report.get("extra") or {}).get("frame_delay_ms", 0)
        if delay >= FRAME_DELAY_MS:
            parts.append(f"RF受信部からのフレームが最大 {delay / 1000:.2f}秒 遅れて届いた")
        return f"{label}: " + "、".join(parts) if parts else ""

    def rows(self):
        """[(process label, Python停止 ms, GC ms, (slowest block label, ms), extra text)] over the window."""
        rows = []
        for process in ("backend", "protocol", "audio", "secret"):
            entries = self.reports.get(process)
            if not entries:
                continue
            lag = max(float(r.get("lag_ms", 0)) for _, r in entries)
            gc_ms = max(float(r.get("gc_ms", 0)) for _, r in entries)
            worst = {}
            for _, report in entries:
                for name, block in top_blocks(report.get("blocks")).items():
                    worst[name] = max(worst.get(name, 0.0), float(block.get("max_ms", 0)))
            slowest = max(worst.items(), key=lambda item: item[1], default=None)
            extra = []
            delay = max(float((r.get("extra") or {}).get("frame_delay_ms", 0)) for _, r in entries)
            if process == "protocol":
                extra.append(f"フレームの遅れ 最大 {delay:.0f} ms")
            if process == "backend":
                gap = max(float(((r.get("blocks") or {}).get("spectrum") or {}).get("gap_ms", 0)) for _, r in entries)
                extra.append(f"データの途切れ 最大 {gap:.0f} ms")
            rows.append((PROCESS_LABELS.get(process, process), lag, gc_ms,
                         (block_label(slowest[0]), slowest[1]) if slowest else None, "・".join(extra)))
        return rows


class ReceptionLoss:
    """全チャンネルの通話で、80 ms バーストがどれだけ欠けたか(直近 QUALITY_WINDOW_SEC)。

    各チャンネルの reception_quality(通話ごとに session が変わる累積カウンタ)の増分を足す。
    モニタを有効にした時点で進行中の通話は、その時点の値を基準にして数えない。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.last = {}                 # channel -> (session, received, lost)
        self.points = deque()          # (time, received, lost) increments
        self.primed = False

    def feed(self, now, channels):
        seen = {}
        for channel, view in (channels or {}).items():
            snapshot = getattr(view, "reception_quality", None)
            if not isinstance(snapshot, dict):
                continue
            session, received, lost = snapshot.get("session"), snapshot.get("received"), snapshot.get("lost")
            if not isinstance(session, str) or type(received) is not int or type(lost) is not int:
                continue
            seen[channel] = (session, received, lost)
            previous = self.last.get(channel)
            if not self.primed:
                continue
            if previous and previous[0] == session and received >= previous[1] and lost >= previous[2]:
                delta = (received - previous[1], lost - previous[2])
            elif previous and previous[0] == session:
                continue               # counters went backwards: ignore this sample
            else:
                delta = (received, lost)   # a call that began since the last sample
            if delta[0] or delta[1]:
                self.points.append((now, *delta))
        self.last = seen
        self.primed = True
        while self.points and now - self.points[0][0] > QUALITY_WINDOW_SEC:
            self.points.popleft()

    def totals(self):
        received = sum(point[1] for point in self.points)
        lost = sum(point[2] for point in self.points)
        return received, lost


class PerfMonitor:
    def __init__(self, tick_interval_sec, sampler=None, audio_tail=None):
        self.rf = RfRate()
        self.audio = audio_tail or AudioHealthTail()
        self.gui = GuiLag(tick_interval_sec)
        self.sampler = sampler or CpuSampler()
        self.breakdown = StallBreakdown()
        self.cpu = {}
        self.cpu_at = None
        self.loss = ReceptionLoss()
        self.history = deque()   # (monotonic, rf ratio, cpu total, backend cpu)
        self.bad_since = None
        self.alerted = False
        self.quality_bad_since = None
        self.quality_alerted = False

    def reset(self):
        """受信の開始時・モニタを有効にしたとき。"""
        self.rf.reset()
        self.audio.start()
        self.breakdown.reset()
        self.gui.last = None
        self.cpu, self.cpu_at = {}, None
        self.bad_since, self.alerted = None, False
        self.loss.reset()
        self.quality_bad_since, self.quality_alerted = None, False

    def update(self, now, spectrum=None, running=True, roles=None, timing=None, channels=None):
        self.gui.tick(now)
        if spectrum:
            self.rf.feed(spectrum)
        self.breakdown.feed(now, timing)
        if running:
            self.loss.feed(now, channels)
        self.audio.poll(now)
        if self.cpu_at is None or now - self.cpu_at >= CPU_INTERVAL_SEC:
            self.cpu_at = now
            self.cpu = self.sampler.sample(roles) if roles is not None else self.sampler.sample()
        snapshot = self._snapshot(now, running)
        if timing:
            ratio = self.rf.ratio()
            extra = "" if ratio is None else (f"RF処理 {ratio * 100:.1f}%（取りこぼし累計 {self.rf.lost_sec:.1f}秒"
                                              f"{self.rf.overflow_text()}）")
            # 後から原因を調べられるように、結果(欠落率)と原因の兆候も 1 分ごとの行に残す
            health = " ".join(f"{label} {item.value}" for label, item in
                              (("受信品質", snapshot.quality), ("RF受信部", snapshot.load)) if item is not None)
            self.breakdown.summary(now, " / ".join(part for part in (extra, health) if part))
        if not self.history or now - self.history[-1][0] >= 1.0:
            self.history.append((now, snapshot.rf_ratio, snapshot.cpu_total, self.cpu.get("backend")))
            while self.history and now - self.history[0][0] > HISTORY_SEC:
                self.history.popleft()
        return snapshot

    def _snapshot(self, now, running):
        ratio = self.rf.ratio() if running else None
        if not running:
            rf = Item(NONE, "停止中", "受信していません。")
        elif ratio is None:
            rf = Item(NONE, "測定中", "10秒ほどで表示します（スペクトルの状態が届かない接続方式では表示できません）。")
        else:
            level = OK if ratio >= RF_WARN else WARN if ratio >= RF_BAD else BAD
            rf = Item(level, f"{min(ratio, 9.99) * 100:.1f}%",
                      f"実時間に対する処理量（直近{RF_WINDOW_SEC:.0f}秒）。100%未満のぶんは取りこぼし。"
                      f"受信開始からの取りこぼし 約{self.rf.lost_sec:.1f}秒{self.rf.overflow_text()}")
        totals = self.audio.totals(now)
        late, under, trim = totals.get("dry_late", 0), totals.get("under", 0), totals.get("trim", 0)
        if not running:
            audio = Item(NONE, "停止中")
        else:
            level = BAD if late >= 3 else WARN if late or under or trim else OK
            audio = Item(level, f"音切れ {late}", f"直近1分: 処理遅れの音切れ {late}・遅着 {totals.get('late_gaps', 0)}・"
                                                  f"出力不足 {under}・キューあふれ {trim}（電波由来の欠落 {totals.get('dry_rf', 0)} は除く）")
        total = self.cpu.get("total")
        if total is None:
            cpu = Item(NONE, "—", "Windows でのみ測れます。")
        else:
            roles = "・".join(f"{name} {value:.0f}%" for name, value in sorted(
                ((k, v) for k, v in self.cpu.items() if k != "total"), key=lambda kv: -kv[1]))
            cpu = Item(OK if total < CPU_WARN else WARN if total < CPU_BAD else BAD, f"{total:.0f}%",
                       f"PC全体。プロセス別（1コア=100%）: {roles}")
        lag = self.gui.worst()
        gui = Item(OK if lag < GUI_WARN_SEC else WARN if lag < GUI_BAD_SEC else BAD, f"{lag:.2f}秒",
                   "画面の更新の遅れ（直近10秒の最大）")
        quality = self._quality_item(running)
        load = self._load_item(now, running, totals)
        return Snapshot(rf, audio, cpu, gui, ratio, total, {k: v for k, v in self.cpu.items() if k != "total"},
                        quality, load, self._diagnosis(running, rf, audio, quality, load))

    def _quality_item(self, running):
        if not running:
            return Item(NONE, "停止中", "受信していません。")
        received, lost = self.loss.totals()
        expected = received + lost
        if expected < QUALITY_MIN_BURSTS:
            return Item(NONE, "通話なし", f"直近{QUALITY_WINDOW_SEC / 60:.0f}分に通話が少なく、判定できません"
                                          f"（{expected} バースト、{QUALITY_MIN_BURSTS} 以上で判定）。")
        share = lost / expected
        level = OK if share < QUALITY_WARN else WARN if share < QUALITY_BAD else BAD
        return Item(level, f"欠落 {share * 100:.0f}%",
                    f"直近{QUALITY_WINDOW_SEC / 60:.0f}分の全通話: 受信 {received}・欠落 {lost} バースト（80 ms）。"
                    "結果の指標です。電波が弱くても PC が重くても増えます。原因は下の判定を見てください。",
                    {OK: "良好", WARN: "低下", BAD: "不良"}[level])

    def _load_item(self, now, running, totals):
        if not running:
            return Item(NONE, "停止中")
        backend = self.cpu.get("backend")
        late = totals.get("late_gaps", 0)
        overflows = self.rf.recent_overflows()
        level, reasons = OK, []

        def raise_to(new, text):
            nonlocal level
            if _RANK[new] > _RANK[level]:
                level = new
            reasons.append(text)

        if backend is not None and backend >= BACKEND_WARN:
            raise_to(WARN if backend < BACKEND_BAD else BAD, f"RF受信部が1コアの {backend:.0f}% を使っている")
        if late >= LATE_WARN:
            raise_to(WARN if late < LATE_BAD else BAD, f"音声の遅着が直近1分に {late} 件")
        if overflows:
            raise_to(WARN, f"SDRのあふれが直近{OVERFLOW_WINDOW_SEC:.0f}秒に {overflows} 回")
        value = "RF受信部 —" if backend is None else f"RF受信部 {backend:.0f}%"
        detail = ("、".join(reasons) + "。" if reasons else "受信の主処理に余裕があります。") + (
            f"（目安: 主処理 {BACKEND_WARN:.0f}% で注意・{BACKEND_BAD:.0f}% で警告。"
            "PC 全体の CPU が低くても、この主処理は1コアで動くため先に詰まります）")
        return Item(level, value, detail, {OK: "余裕あり", WARN: "余裕少", BAD: "余裕なし"}.get(level, ""))

    @staticmethod
    def _diagnosis(running, rf, audio, quality, load):
        if not running:
            return ""
        signs = [name for name, item in (("RF処理", rf), ("音声", audio), ("RF受信部の余裕", load))
                 if item.level in (WARN, BAD)]
        if quality.level in (WARN, BAD):
            if signs:
                return ("受信品質が下がっています。PC 側の負荷の兆候があります（" + "・".join(signs) + "）。"
                        "AI 学習など他の重い処理を止めるか、優先度を下げて、変わるか比べてください。")
            return ("受信品質が下がっていますが、PC 側の負荷の兆候は見つかりません。"
                    "電波側（アンテナ・ゲイン・混信・電波状況）の可能性が高いです（測っていない要因もあります）。")
        if signs:
            return "受信品質は保たれていますが、PC の余裕が少なくなっています（" + "・".join(signs) + "）。"
        if quality.level == OK:
            return "問題の兆候は見つかりません。"
        return ""

    @staticmethod
    def cause(snapshot):
        """('pc' | 'pc_margin' | 'radio' | 'ok' | 'none', 画面用の短い語): 受信品質が下がっている原因が
        PC側(RF処理・音声・受信部の余裕に兆候がある)か電波側(兆候なし)か。_diagnosis と同じ規則。"""
        if snapshot.quality is None:
            return "none", "—"
        signs = any(item is not None and item.level in (WARN, BAD) for item in (snapshot.rf, snapshot.audio, snapshot.load))
        if snapshot.quality.level in (WARN, BAD):
            return ("pc", "PC負荷") if signs else ("radio", "電波")
        if signs:
            return "pc_margin", "PC余裕少"
        return ("ok", "異常なし") if snapshot.quality.level == OK else ("none", "—")

    def quality_alert(self, now, snapshot):
        """'low' / 'recovered' / None. 受信品質の不良が QUALITY_BAD_HOLD_SEC 続いたら1回、戻ったら1回。"""
        level = snapshot.quality.level if snapshot.quality is not None else NONE
        if level == BAD:
            if self.quality_bad_since is None:
                self.quality_bad_since = now
            if not self.quality_alerted and now - self.quality_bad_since >= QUALITY_BAD_HOLD_SEC:
                self.quality_alerted = True
                return "low"
        elif level in (OK, WARN):
            self.quality_bad_since = None
            if self.quality_alerted:
                self.quality_alerted = False
                return "recovered"
        return None

    def alert(self, now, snapshot):
        """'bad' / 'recovered' / None. RF の処理落ちが続いたら1回、戻ったら1回。"""
        if snapshot.rf.level == BAD:
            if self.bad_since is None:
                self.bad_since = now
            if not self.alerted and now - self.bad_since >= BAD_HOLD_SEC:
                self.alerted = True
                return "bad"
        elif snapshot.rf.level in (OK, WARN):
            self.bad_since = None
            if self.alerted:
                self.alerted = False
                return "recovered"
        return None
