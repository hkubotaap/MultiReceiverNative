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
"""利用監視の集計・記録（画面なし）。

受信中ずっと動く部分: 交信の判定（UsageMonitor）、ch の混雑度（OccupancyTracker）、
日ごとの交信ログと無線機ごとの統計の書き込み、許可リスト・CSM別名ファイルの読み込み、
違反・未登録の通知の間引き。Qt の利用監視ウインドウ（app/usage_monitor_window.py）と
ネイティブ版の管理サービス（core/ui/controller.py）が同じものを使う。
"""
import time
from pathlib import Path

from app.usage_monitor import (LOG_DIRECTORY, RULES_FILE, STATS_FILE, VERDICT_LABELS, OccupancyTracker, RadioStats,
                               UsageMonitor, append_call_log, call_log_path, load_csm_aliases, load_rules, read_call_log)

RULES_CHECK_SEC = 2.0
STATE_SAVE_SEC = 300.0          # congestion history is written this often (and on stop/close)
OCCUPANCY_FILE = "occupancy.npz"
ALIAS_FILE = "csm_alias.csv"
DEFAULT_ALERT_COOLDOWN_MIN = 10


class UsageRecorder:
    def __init__(self, data_dir_of, notify, enabled=True, notify_alerts=True,
                 cooldown_minutes=DEFAULT_ALERT_COOLDOWN_MIN):
        """``data_dir_of()`` returns the current data folder; ``notify(title, body)`` shows an alert."""
        self.enabled = bool(enabled)
        self.notify_alerts = bool(notify_alerts)
        self.cooldown_minutes = int(cooldown_minutes)
        self.data_dir_of = data_dir_of
        self.notify = notify
        self.alert_last = {}         # (csm, verdict, reasons) -> wall time of the last notice
        self.alert_suppressed = {}   # same key -> notices held back since then
        self.saved_at = time.monotonic()
        self.monitor = UsageMonitor()
        self.tracker = OccupancyTracker()
        self.channel_ids = ()
        self.columns = []
        self.labels = {}
        self.open_ids = set()
        self.aliases = {}
        self.rules_stamp = None
        self.rules_checked = 0.0
        self.stats = RadioStats.load(self.stats_path(), self.log_dir())

    # --- files ------------------------------------------------------------------------
    def log_dir(self):
        return Path(self.data_dir_of()) / LOG_DIRECTORY

    def stats_path(self):
        return self.log_dir() / STATS_FILE

    def rules_path(self):
        return Path(self.data_dir_of()) / RULES_FILE

    def occupancy_path(self):
        return self.log_dir() / OCCUPANCY_FILE

    def file_stamp(self):
        """(mtime, size) of the rules and alias files; None for a missing file."""
        stamps = []
        for path in (self.rules_path(), self.rules_path().parent / ALIAS_FILE):
            try:
                stat = path.stat()
                stamps.append((stat.st_mtime_ns, stat.st_size))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def load_rules(self):
        """Read the permit list and CSM aliases into the monitor. Returns (rules, errors, re-judged calls)."""
        path = self.rules_path()
        self.rules_stamp = self.file_stamp()
        rules, errors = load_rules(path)
        self.aliases = load_csm_aliases(path.parent / ALIAS_FILE)
        return rules, errors, self.monitor.set_rules(rules)

    def rules_file_changed(self, now):
        """True (at most every RULES_CHECK_SEC) when another tool saved the rules or alias file."""
        if now - self.rules_checked < RULES_CHECK_SEC:
            return False
        self.rules_checked = now
        return self.file_stamp() != self.rules_stamp

    def restore_history(self):
        """Today's finished calls come back from the daily log after a restart."""
        calls = read_call_log(call_log_path(self.log_dir(), time.time()))
        self.monitor.restore(calls)   # the monitor keeps what fits (identified calls and CSM不明 apart)

    # --- monitoring -----------------------------------------------------------------
    def set_columns(self, columns):
        columns = list(columns)
        ids = tuple(column.channel_id for column in columns)
        self.columns = columns
        self.labels = {column.channel_id: column.label.replace(" CH", "") for column in columns}
        if ids != self.channel_ids:
            if self.channel_ids:
                self.save_state()
            self.channel_ids = ids
            self.tracker.reset(ids)
            self.tracker.load(self.occupancy_path())

    def log_calls(self, calls):
        counted = False
        for call in calls:
            try:
                append_call_log(self.log_dir(), call, call.started, self.aliases)
            except OSError:
                pass
            if call.csm:
                self.stats.add(call)
                counted = True
        if counted:
            try:
                self.stats.save(self.stats_path())
            except OSError:
                pass

    def feed(self, channels, columns, now=None, receiving=True):
        """One poll. ``receiving`` False (stack stopped) pauses the congestion clock.

        Returns the calls that newly failed their permit (already notified when ``notify_alerts``).
        Checking the rules file is the caller's (the Qt window keeps unsaved table edits).
        """
        if not self.enabled:
            return []
        now = time.time() if now is None else now
        if [c.channel_id for c in columns] != list(self.channel_ids):
            self.set_columns(columns)
        self.open_ids = {cid for cid, view in channels.items() if view.rx_status == "OPEN"}
        if receiving:
            # A CSM or CRC-checked SACCH confirms a real transmission (noise can fake a sync word).
            confirmed = {cid for cid in self.open_ids if channels[cid].csm or channels[cid].sacch}
            self.tracker.update(self.open_ids, now, confirmed)
        else:
            self.tracker.pause()
        if time.monotonic() - self.saved_at >= STATE_SAVE_SEC:
            self.save_state()
        alerts, ended = self.monitor.update(channels, self.columns, now)
        self.log_calls(ended)
        if self.notify_alerts:
            for call in alerts:
                self.alert(call)
        return alerts

    def alert(self, call, now=None):
        """Notify, at most once per interval for the same CSM, verdict and reasons."""
        now = time.time() if now is None else now
        key = (call.csm, call.verdict, call.reasons)
        cooldown = self.cooldown_minutes * 60
        if cooldown and now - self.alert_last.get(key, float("-inf")) < cooldown:
            self.alert_suppressed[key] = self.alert_suppressed.get(key, 0) + 1
            return False
        held = self.alert_suppressed.pop(key, 0)
        self.alert_last[key] = now
        alias = self.aliases.get(call.csm or "", "")
        who = f"CSM {call.csm}" + (f"（{alias}）" if alias else "") if call.csm else "CSM不明"
        self.notify(f"利用監視: {VERDICT_LABELS[call.verdict]}  {call.channel_label}",
                    f"{who}  ·  " + " / ".join(call.reasons)
                    + (f"  （前回の通知から同じ内容 ほか{held}件）" if held else ""))
        return True

    def set_enabled(self, enabled):
        """Switch monitoring on/off. Off: live calls end (and are logged) and nothing is tracked.

        Returns False when nothing changed."""
        enabled = bool(enabled)
        if enabled == self.enabled:
            return False
        self.enabled = enabled
        if not enabled:
            self.log_calls(self.monitor.finish_all())
            self.tracker.pause()
            self.open_ids = set()
        return True

    def finish_live_calls(self):
        """受信停止・アプリ終了: まだ続いている交信を終わらせてログに書く。

        交信は「2秒受信がない」ことで終わるが、その判定は受信と一緒に止まるため、
        停止の瞬間に交信中だった分は、そのまま閉じるとログにも通話回数にも残らなかった。
        終了時刻は最後に受信した時刻のまま。"""
        ended = self.monitor.finish_all()
        if ended:
            self.log_calls(ended)
        return ended

    def save_state(self):
        """Write the congestion history; called periodically and when receiving stops or the GUI closes."""
        self.saved_at = time.monotonic()
        if not self.channel_ids:
            return
        try:
            self.tracker.save(self.occupancy_path())
        except OSError:
            pass
