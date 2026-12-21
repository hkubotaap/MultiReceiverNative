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
"""Facility radio-usage monitor: permit rules per CSM and channel congestion.

Pure logic, fed from the GUI poll with the same ``ChannelView`` dict as the
call notifier. One call is one OPEN run on a channel (the protocol service
clears CSM/SACCH after a 2 s gap); a different CSM inside a run starts a new
call, since that is another radio answering.

A call is checked against every permit rule of its CSM and passes when any one
rule matches all the fields it sets. A blank field allows any value, and a
field may list several values ("12,13"). The secret number (秘話番号) is the
scramble key the secret service confirmed, so it is checked only on secret
calls; require secret operation with 秘話=ON.
"""
import csv
import datetime
import functools
import json
import math
import re
import time
import os
import uuid
from collections import deque
from dataclasses import dataclass, field, replace
from core.audio.reception_quality import COUNT_FIELDS, quality_percent, validated_snapshot
from core.crypto.secret_key import format_secret_key, parse_secret_key
from pathlib import Path

import numpy as np

CALL_END_GAP_SEC = 2.0
DATA_STATUS = "DQPSK"   # ChannelView.audio_status of π/4-DQPSK data (app.dqpsk_overlay)
RULES_FILE = "permit_rules.csv"
LOG_DIRECTORY = "monitor"
RULE_HEADER = ("csm", "uc", "key", "ch", "secret", "note")
REGISTERED_FIELD = "registered"      # YYYY-MM-DD the row was added ("" = before dates were kept)
STATS_FILE = "radio_stats.json"
# Secret-service results that pin the key; "Search Miss"/"Collecting" do not. Only a key
# from manual_keys.csv ("Manual Key") is human-confirmed; the others are model estimates,
# which may be wrong, so a mismatch with them is "unverified", never a violation.
MANUAL_KEY_STATUSES = frozenset({"Manual Key"})
ESTIMATED_KEY_STATUSES = frozenset({"Current Key Verified", "Global Cache Hit", "Full Search Hit"})
CONFIRMED_KEY_STATUSES = MANUAL_KEY_STATUSES | ESTIMATED_KEY_STATUSES

OK, VIOLATION, UNREGISTERED, UNVERIFIED, PENDING, NO_CSM = (
    "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "PENDING", "NO_CSM")
VERDICT_LABELS = {OK: "適合", VIOLATION: "違反", UNREGISTERED: "未登録", UNVERIFIED: "未確定",
                  PENDING: "確認中", NO_CSM: "CSM不明"}
ALERT_VERDICTS = frozenset({VIOLATION, UNREGISTERED})

_SECRET_WORDS = {"ON": True, "1": True, "秘話": True, "OFF": False, "0": False, "平文": False}


# --- permit rules -------------------------------------------------------------

def channel_key(text):
    """Normalised channel token: "3R CH15" / "3r15" -> "3R15", "CH 07" -> "7".

    A token with a decimal point is a frequency in MHz, kept in Hz.
    """
    text = str(text).strip().upper().replace("　", "")
    if not text:
        return None
    if "." in text:
        try:
            return int(round(float(text.replace("MHZ", "")) * 1e6))
        except ValueError:
            return None
    text = re.sub(r"\s+|（.*?）|\(.*?\)", "", text)
    match = re.fullmatch(r"(.*?)CH?0*(\d+)", text) or re.fullmatch(r"(.*?)0*(\d+)", text)
    if not match:
        return text
    group = "" if match.group(1) in ("", "CH") else match.group(1)
    return f"{group}{int(match.group(2))}"


# Log rows name the same few channels over and over: normalise each label once.
_log_label_key = functools.lru_cache(maxsize=4096)(channel_key)


def column_keys(column):
    """Keys a waterfall column answers to: its label and its frequency."""
    group = "" if column.group == "CH" else column.group
    keys = {f"{group}{column.number}"}
    if column.frequency_hz:
        keys.add(int(round(column.frequency_hz)))
    return keys


def _split(text, separators=r"[,、，/\s]+"):
    for token in re.split(separators, str(text or "")):
        token = token.strip()
        if token and token not in ("*", "-", "任意"):
            yield token


@dataclass(frozen=True)
class PermitRule:
    csm: str
    user_codes: frozenset | None = None
    keys: frozenset | None = None
    channels: frozenset | None = None
    secret: bool | None = None
    note: str = ""
    # When the row was added. Not part of equality: the same permission added on
    # another day is still a duplicate.
    registered: str = field(default="", compare=False)

    @classmethod
    def parse(cls, csm, uc="", key="", ch="", secret="", note="", registered=""):
        """Build a rule from the CSV/editor text; raises ValueError on bad input."""
        csm = str(csm).strip()
        if not csm:
            raise ValueError("CSMが空です")

        def numbers(text, name, upper):
            values = set()
            for token in _split(text):
                if not token.isdigit() or int(token) > upper:
                    raise ValueError(f"{name}「{token}」は0〜{upper}の数字で指定してください")
                values.add(int(token))
            return frozenset(values) or None

        # Channels split on commas/slashes only, so "3R CH15" keeps its space.
        channels = frozenset(key for key in map(channel_key, _split(ch, r"[,、，/]+")) if key is not None) or None
        secret_text = str(secret or "").strip().upper()
        if secret_text in ("", "*", "-", "任意"):
            secret_value = None
        elif secret_text in _SECRET_WORDS:
            secret_value = _SECRET_WORDS[secret_text]
        else:
            raise ValueError(f"秘話「{secret}」は ON / OFF / 空欄 で指定してください")
        registered = str(registered or "").strip()
        if registered and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", registered):
            raise ValueError(f"登録日「{registered}」は YYYY-MM-DD で指定してください")
        keys = frozenset(parse_secret_key(token) for token in _split(key)) or None
        return cls(csm, numbers(uc, "UC", 511), keys, channels,
                   secret_value, str(note or "").strip(), registered)

    def registered_from(self, old=None, today=None):
        """This rule dated as a new row (today) or, when it replaces ``old``, keeping old's date."""
        date = old.registered if old is not None else (today or time.strftime("%Y-%m-%d"))
        return replace(self, registered=date)

    def cells(self):
        """Text for the CSV/editor, the inverse of ``parse``."""
        def join(values):
            return ",".join(str(v) for v in sorted(values, key=str)) if values else ""

        channels = sorted(f"{v / 1e6:.5f}" if isinstance(v, int) else v for v in self.channels or ())
        secret = "" if self.secret is None else "ON" if self.secret else "OFF"
        keys = ",".join(format_secret_key(k) for k in sorted(self.keys or ()))
        return (self.csm, join(self.user_codes), keys, ",".join(channels), secret, self.note)


def load_rules(path):
    """Rules from ``permit_rules.csv``; returns (rules, errors). A missing file is no rules."""
    path = Path(path)
    if not path.exists():
        return [], []
    rules, errors = [], []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        lines = [line for line in handle if line.strip() and not line.lstrip().startswith("#")]
    for number, row in enumerate(csv.DictReader(lines), start=2):
        try:
            rules.append(PermitRule.parse(*(row.get(name) or "" for name in RULE_HEADER),
                                          registered=row.get(REGISTERED_FIELD) or ""))
        except ValueError as exc:
            errors.append(f"{number}行目: {exc}")
    return rules, errors


def save_rules(path, rules):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
        handle.write("# 施設の無線機の利用許可 (CSMごとに複数行可)。空欄は任意、複数値は 12,13 のように区切る。\n")
        handle.write("# ch は 3R15 のようなch名か MHz (351.29375)、secret は ON / OFF。\n")
        writer = csv.writer(handle)
        writer.writerow(RULE_HEADER + (REGISTERED_FIELD,))
        writer.writerows(rule.cells() + (rule.registered,) for rule in rules)
    tmp.replace(path)


def load_csm_aliases(path):
    aliases = {}
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as handle:
            lines = [line for line in handle if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        return aliases
    for row in csv.DictReader(lines):
        csm, alias = (row.get("csm") or "").strip(), (row.get("alias") or "").strip()
        if csm and alias:
            aliases[csm] = alias
    return aliases


# --- per-call verdicts --------------------------------------------------------

@dataclass
class CallRecord:
    channel_id: int
    channel_label: str
    frequency_hz: float | None
    started: float
    last_open: float
    csm: str | None = None
    user_code: int | None = None
    encrypted: bool | None = None
    key: int | None = None
    verdict: str = PENDING
    reasons: tuple = ()
    rule_note: str = ""
    ended: bool = False
    alerted: bool = False
    channel_keys: frozenset = frozenset()   # what a rule's ch field may name
    key_estimated: bool = False             # ``key`` came from the key search, not manual_keys.csv
    data: bool = False                      # π/4-DQPSK data (app.dqpsk_overlay): CSM only, no UC/秘話
    # Reception quality over the call: level above the noise floor (dB, from the
    # spectrum) and the voice CRC rate (%), summed per poll. A restored log row
    # carries only the means (count 1).
    level_sum: float = 0.0
    level_count: int = 0
    crc_sum: float = 0.0
    crc_count: int = 0
    reception: dict | None = None
    _reception_sessions: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def duration(self):
        return max(0.0, self.last_open - self.started)

    @property
    def level_db(self):
        return self.level_sum / self.level_count if self.level_count else None

    @property
    def crc_percent(self):
        return self.crc_sum / self.crc_count if self.crc_count else None

    @property
    def loss_percent(self):
        q = self.reception
        return (100 * q["lost"] / (q["received"] + q["lost"])) if q and q["received"] and not q["loss_unknown"] else None

    @property
    def max_gap_ms(self):
        return self.reception["max_gap_ms"] if self.loss_percent is not None else None

    @property
    def fec_percent(self):
        q = self.reception
        return 100 * q["fec_bad"] / q["voice"] if q and q["voice"] and not q["fec_unknown"] else None

    @property
    def valid_percent(self):
        return quality_percent(self.reception)

    def add_reception(self, snapshot, allow_new=True):
        snapshot = validated_snapshot(snapshot)
        if self.data or snapshot is None:
            return
        if snapshot["csm"] and self.csm and snapshot["csm"] != self.csm:
            return
        if snapshot["updated"] < self.started - .5 or snapshot["started"] < self.started - .5:
            return  # old status, or monitoring joined midway: the earlier counts cannot be separated
        session = snapshot["session"]
        if not allow_new and self._reception_sessions and session not in self._reception_sessions:
            return
        previous = self._reception_sessions.get(session)
        if previous is not None and snapshot["received"] < previous["received"]:
            return
        self._reception_sessions[session] = snapshot
        self.reception = {key: sum(q[key] for q in self._reception_sessions.values()) for key in COUNT_FIELDS}
        self.reception["max_gap_ms"] = max(q["max_gap_ms"] for q in self._reception_sessions.values())

    def add_quality(self, level_db, crc_percent):
        if level_db is not None and math.isfinite(level_db):
            self.level_sum += float(level_db)
            self.level_count += 1
        if crc_percent is not None and math.isfinite(crc_percent):
            self.crc_sum += float(crc_percent)
            self.crc_count += 1


def evaluate(call, rules_by_csm, channel_keys):
    """(verdict, reasons, note) for a call against the rules of its CSM."""
    if call.csm is None:
        return (NO_CSM if call.ended else PENDING), (), ""
    candidates = rules_by_csm.get(call.csm)
    if not candidates:
        return UNREGISTERED, ("許可リストにないCSM",), ""
    best = None
    data = getattr(call, "data", False)   # call-like objects without the field are voice
    for rule in candidates:
        # DQPSK data carries no SACCH, so its UC and secret mode are not judged.
        checks = [] if data else [("UC", rule.user_codes, call.user_code),
                                       ("秘話ON/OFF", None if rule.secret is None else {rule.secret}, call.encrypted)]
        if call.encrypted:
            checks.append(("秘話番号", rule.keys, call.key))
        wrong = ["ch"] if rule.channels is not None and not (rule.channels & channel_keys) else []
        unknown = []
        for name, allowed, seen in checks:
            if allowed is None:
                continue
            if seen is None:
                unknown.append(name)
            elif seen in allowed:
                continue
            elif name == "秘話番号" and call.key_estimated:
                unknown.append("秘話番号(推定鍵と不一致)")   # a disagreeing estimate may simply be wrong
            else:
                wrong.append(name)
        score = (len(wrong), len(unknown))
        if best is None or score < best[0]:
            best = (score, wrong, unknown, rule)
    _, wrong, unknown, rule = best
    if wrong:
        return VIOLATION, tuple(f"{name}不一致" for name in wrong), rule.note
    if unknown:
        return (UNVERIFIED if call.ended else PENDING), tuple(f"{name}未確定" for name in unknown), rule.note
    return OK, (), rule.note


@dataclass
class UsageMonitor:
    """Live calls, and the finished ones kept for the header counts and the call lists.

    Calls without a CSM (squelch openings on noise: 97 % of a day's 3,144 calls on
    2026-10-12) are kept apart. In one shared 500-call history they pushed every
    identified call out within ~45 minutes, so a header said 未登録 1 while its list
    was empty. Identified calls are now kept up to ``history_size`` and the header
    counts what is kept, so a count and its list always agree; CSM不明 keeps only the
    newest ``noise_history_size`` but counts all of them.
    """
    rules: list = field(default_factory=list)
    history_size: int = 5000
    noise_history_size: int = 500
    calls: dict = field(default_factory=dict)       # channel_id -> live CallRecord
    finished: deque = field(default_factory=deque)  # identified finished calls, newest first
    noise: deque = field(default_factory=deque)     # CSM不明 finished calls, newest first
    noise_total: int = 0

    def __post_init__(self):
        self.set_rules(self.rules)
        self.finished = deque(self.finished, maxlen=self.history_size)
        self.noise = deque(self.noise, maxlen=self.noise_history_size)

    @property
    def counts(self):
        """Finished calls per verdict (CSM不明: all since start / reset)."""
        counts = {}
        for call in self.finished:
            counts[call.verdict] = counts.get(call.verdict, 0) + 1
        if self.noise_total:
            counts[NO_CSM] = self.noise_total
        return counts

    def history(self):
        """Every kept finished call, newest first."""
        return sorted(list(self.finished) + list(self.noise), key=lambda call: call.started, reverse=True)

    def _keep(self, call):
        if call.verdict == NO_CSM:
            self.noise.appendleft(call)
            self.noise_total += 1
        else:
            self.finished.appendleft(call)

    def set_rules(self, rules):
        """Replace the rules and re-judge the live and kept calls; returns the calls whose verdict changed."""
        self.rules = list(rules)
        self._by_csm = {}
        for rule in self.rules:
            self._by_csm.setdefault(rule.csm, []).append(rule)
        changed = []
        # CSM不明 calls stay CSM不明 whatever the rules say.
        for call in list(self.calls.values()) + list(self.finished):
            before = call.verdict
            self._judge(call)
            if call.verdict != before:
                changed.append(call)
        return changed

    def rules_for(self, csm):
        return list(self._by_csm.get(csm, ()))

    def calls_with(self, verdict=None):
        """Live calls then kept finished calls, newest first; `verdict` None = live calls only."""
        if verdict is None:
            return self.live()
        return [call for call in self.live() + self.history() if call.verdict == verdict]

    def update(self, channels, columns, now):
        """Fold one poll in. Returns (alerts, ended): newly failing and just-finished calls."""
        by_id = {column.channel_id: column for column in columns}
        alerts, ended = [], []
        for channel_id, view in channels.items():
            if view.rx_status != "OPEN":
                if channel_id in self.calls:
                    self.calls[channel_id].add_reception(getattr(view, "reception_quality", None), allow_new=False)
                continue
            column = by_id.get(channel_id)
            sacch = view.sacch or {}
            data = view.audio_status == DATA_STATUS
            call = self.calls.get(channel_id)
            if call is not None and (now - call.last_open > CALL_END_GAP_SEC or call.data != data or
                                     (view.csm and call.csm and view.csm != call.csm)):
                call.add_reception(getattr(view, "reception_quality", None), allow_new=False)
                ended.append(self._finish(channel_id))
                call = None
            if call is None:
                call = self.calls[channel_id] = CallRecord(
                    channel_id, column.label if column else f"CH {channel_id:02d}",
                    column.frequency_hz if column else None, now, now,
                    channel_keys=frozenset(column_keys(column) if column else {str(channel_id)}), data=data)
            call.last_open = now
            call.csm = view.csm or call.csm
            if sacch.get("UserCode") is not None:
                call.user_code = sacch["UserCode"]
            if sacch.get("CallStat") in (0, 1):
                call.encrypted = sacch["CallStat"] == 1
            if view.audio_status in ("Key required", "Replaying from start"):
                call.encrypted = True
            call.add_quality(getattr(view, "signal_db", None), None if data else view.crc_percent)
            call.add_reception(getattr(view, "reception_quality", None))
            if call.encrypted and view.secret_key:
                if view.secret_status in MANUAL_KEY_STATUSES:
                    call.key, call.key_estimated = view.secret_key, False
                elif view.secret_status in ESTIMATED_KEY_STATUSES and (call.key is None or call.key_estimated):
                    call.key, call.key_estimated = view.secret_key, True
            self._judge(call)
            if call.verdict in ALERT_VERDICTS and not call.alerted:
                call.alerted = True
                alerts.append(call)
        for channel_id, call in tuple(self.calls.items()):
            if now - call.last_open > CALL_END_GAP_SEC:
                ended.append(self._finish(channel_id))
        return alerts, ended

    def _judge(self, call):
        call.verdict, call.reasons, call.rule_note = evaluate(call, self._by_csm, call.channel_keys)

    def _finish(self, channel_id):
        call = self.calls.pop(channel_id)
        call.ended = True
        self._judge(call)
        self._keep(call)
        return call

    def live(self):
        return sorted(self.calls.values(), key=lambda call: call.started, reverse=True)

    def finish_all(self):
        """End every live call now (monitoring switched off); returns them for the log."""
        return [self._finish(channel_id) for channel_id in tuple(self.calls)]

    def restore(self, calls):
        """Put ended calls (oldest first, e.g. today's log) back, judged by the current rules."""
        for call in calls:
            call.ended = True
            call.alerted = True   # already notified (or not) when it happened
            self._judge(call)
            self._keep(call)

    def reset_counts(self):
        self.finished.clear()
        self.noise.clear()
        self.noise_total = 0


# A call's recording starts with its first voice burst, within a few seconds
# of the monitor seeing the channel open (both use the PC clock).
RECORDING_MATCH_SEC = 3.0


def find_recording(data_dir, call):
    """The raw recording (.t98raw) of ``call``, or None.

    Matched by frequency (in the file name) and start time: the closest start
    within RECORDING_MATCH_SEC of the call's span. DQPSK data has no voice
    recording; calls below the minimum length / CRC were never saved.
    """
    if getattr(call, "data", False) or not call.frequency_hz:
        return None
    frequency = int(round(call.frequency_hz))
    first, last = call.started - RECORDING_MATCH_SEC, max(call.last_open, call.started) + RECORDING_MATCH_SEC
    days = {time.strftime("%Y-%m-%d", time.localtime(moment)) for moment in (first, last)}
    best = None
    for day in days:
        folder = Path(data_dir) / "raw" / day
        if not folder.is_dir():
            continue
        for path in folder.glob(f"*_{frequency}_*.t98raw"):
            try:
                stamp = time.strptime(path.name[:15], "%Y%m%d_%H%M%S")
                started = time.mktime(stamp) + int(path.name[16:22]) / 1e6
            except (ValueError, IndexError):
                continue
            if first <= started <= last:
                distance = abs(started - call.started)
                if best is None or distance < best[0]:
                    best = (distance, path)
    return best[1] if best else None


def call_log_row(call, wall_start, aliases=None):
    """CSV row for the daily call log."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(wall_start))
    alias = (aliases or {}).get(call.csm or "", "")
    return (stamp, f"{call.duration:.1f}", call.channel_label,
            f"{call.frequency_hz / 1e6:.5f}" if call.frequency_hz else "",
            call.csm or "", alias, "" if call.user_code is None else call.user_code,
            "" if call.encrypted is None else "ON" if call.encrypted else "OFF",
            "" if call.key is None else f"{format_secret_key(call.key)}(推定)" if call.key_estimated else format_secret_key(call.key),
            VERDICT_LABELS[call.verdict], " / ".join(call.reasons), DATA_LABEL if call.data else "音声",
            "" if call.level_db is None else f"{call.level_db:.1f}",
            "" if call.crc_percent is None else f"{call.crc_percent:.0f}",
            *((call.reception or {}).get(key, "") for key in COUNT_FIELDS + ("max_gap_ms",)))


LOG_STAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


def parse_log_stamp(text):
    """Epoch seconds of a log start time, exactly ``time.mktime(time.strptime(text, LOG_STAMP_FORMAT))``
    (ValueError when it is not one). The zero-padded form the log writes skips strptime,
    which was most of the time spent reading a log (a busy day has ~50k rows)."""
    if len(text) == 19 and text[4] == "-" and text[7] == "-" and text[10] == " " \
            and text[13] == ":" and text[16] == ":":
        digits = text[0:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16] + text[17:19]
        if digits.isascii() and digits.isdigit():
            fields = (int(text[0:4]), int(text[5:7]), int(text[8:10]),
                      int(text[11:13]), int(text[14:16]), int(text[17:19]))
            try:
                datetime.datetime(*fields)   # strptime's range checks (a leap second goes the slow way)
            except ValueError:
                pass
            else:
                return time.mktime(fields + (0, 0, -1))
    return time.mktime(time.strptime(text, LOG_STAMP_FORMAT))


DATA_LABEL = "データ(DQPSK)"
LOG_HEADER = ("開始", "秒", "ch", "MHz", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由", "種別",
              "受信レベル(dB)", "CRC(%)", "受信80ms数", "内部欠落80ms数", "欠落未記録数",
              "音声20ms数", "FEC信頼不可20ms数", "割当不明20ms数", "FEC未確認20ms数", "最長内部欠落ms")
# Older logs end before 種別 (all voice) or before the quality columns.
LOG_MIN_FIELDS = 11


def call_log_path(directory, wall_time):
    return Path(directory) / f"usage_{time.strftime('%Y-%m-%d', time.localtime(wall_time))}.csv"


def append_call_log(directory, call, wall_start, aliases=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = call_log_path(directory, wall_start)
    new = not path.exists()
    if not new:
        _upgrade_log_header(path)
    with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if new:
            writer.writerow(LOG_HEADER)
        writer.writerow(call_log_row(call, wall_start, aliases))
    return path


_LOG_HEADER_IDENTITIES = {}


def _upgrade_log_header(path):
    """Extend an old day's header once; preserve all existing measurement rows."""
    before = path.stat()
    if _LOG_HEADER_IDENTITIES.get(path) == before.st_ino:
        return
    with path.open("rb") as stream:
        first = stream.readline()
        header = next(csv.reader([first.decode("utf-8-sig").strip()]), [])
        if tuple(header) == LOG_HEADER:
            _LOG_HEADER_IDENTITIES[path] = before.st_ino
            return
        if not header or tuple(header) != LOG_HEADER[:len(header)]:
            return
        rest = stream.read()
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerow(LOG_HEADER)
        with temporary.open("ab") as stream:
            stream.write(rest)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            return  # another writer appended; try the migration on the next call
        os.replace(temporary, path)
        _LOG_HEADER_IDENTITIES[path] = path.stat().st_ino
    finally:
        temporary.unlink(missing_ok=True)


def read_call_log(path):
    """Ended CallRecords from a daily log (oldest first); unreadable rows are skipped."""
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError:
        return []
    return [call for call in map(call_from_log_row, rows[1:]) if call is not None]


def call_from_log_row(row):
    """One daily-log CSV row as an ended CallRecord, or None when it is not one."""
    if len(row) < LOG_MIN_FIELDS:
        return None
    stamp, seconds, label, mhz, csm, _alias, uc, secret, key, _verdict, _reasons = row[:LOG_MIN_FIELDS]
    data = len(row) > LOG_MIN_FIELDS and row[LOG_MIN_FIELDS] == DATA_LABEL
    level = _optional_float(row, LOG_MIN_FIELDS + 1)
    crc = _optional_float(row, LOG_MIN_FIELDS + 2)
    try:
        started = parse_log_stamp(stamp)
        duration = float(seconds)
        frequency = float(mhz) * 1e6 if mhz else None
    except ValueError:
        return None
    keys = {key for key in (_log_label_key(label),) if key is not None}
    if frequency:
        keys.add(int(round(frequency)))
    match = re.fullmatch(r"(\d+)(\(推定\))?", key)
    reception = None
    try:
        values = row[14:22]
        if len(values) == 8 and all(value.isascii() and value.isdigit() for value in values):
            reception = dict(zip(COUNT_FIELDS + ("max_gap_ms",), map(int, values)))
            if reception["fec_bad"] > reception["voice"] or reception["loss_unknown"] > reception["received"]:
                reception = None
    except (ValueError, TypeError):
        pass
    return CallRecord(
        0, label, frequency, started, started + duration, csm or None,
        int(uc) if uc.isdigit() else None, {"ON": True, "OFF": False}.get(secret),
        int(match.group(1)) if match else None, ended=True, alerted=True,
        channel_keys=frozenset(keys), key_estimated=bool(match and match.group(2)), data=data,
        level_sum=level or 0.0, level_count=int(level is not None),
        crc_sum=crc or 0.0, crc_count=int(crc is not None), reception=None if data else reception)


def _optional_float(row, index):
    try:
        value = float(row[index])
    except (IndexError, ValueError):
        return None
    return value if math.isfinite(value) else None


class RadioStats:
    """All-time call count and last call per CSM, kept in ``monitor/radio_stats.json``.

    Built once from the daily logs when the file does not exist yet, then updated
    as calls end, so the count also covers days before the file was created.
    """

    def __init__(self, calls=None):
        self.calls = dict(calls or {})   # csm -> [count, last call end (epoch s)]

    def add(self, call):
        if not call.csm:
            return
        entry = self.calls.setdefault(call.csm, [0, 0.0])
        entry[0] += 1
        entry[1] = max(entry[1], call.last_open)

    def get(self, csm):
        """(count, last call end) or (0, None)."""
        entry = self.calls.get(csm)
        return (entry[0], entry[1]) if entry else (0, None)

    @classmethod
    def from_logs(cls, log_dir):
        stats = cls()
        for path in sorted(Path(log_dir).glob("usage_*.csv")):
            for call in read_call_log(path):
                stats.add(call)
        return stats

    @classmethod
    def load(cls, path, log_dir, build=True):
        """Read the stats file; if it is missing (and ``build``), rebuild it from the logs and save it."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls({csm: [int(count), float(last)] for csm, (count, last) in data.get("calls", {}).items()})
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        stats = cls.from_logs(log_dir)
        if build:
            try:
                stats.save(path)
            except OSError:
                pass
        return stats

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "calls": self.calls}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


def format_last_call(last):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else "—"


# --- congestion -----------------------------------------------------------------

@dataclass(frozen=True)
class ChannelLoad:
    channel_id: int
    now: float            # busy share of the last 60 s (0..1)
    average: float        # busy share over the window
    peak: float           # busiest whole minute in the window
    low: float            # quietest observed minute in the window
    peak_minute: float | None   # wall time of the busiest minute
    calls: int            # call starts in the window
    minutes: np.ndarray   # per-minute share, oldest first (NaN = not observed)
    noise: float = 0.0    # share of the window open without a decoded CSM/SACCH (not counted as busy)


class OccupancyTracker:
    """Per-channel busy time, in 1 s slots for "now" and 1 min slots for 24 h.

    With squelch fully open, noise is sometimes mistaken for a sync word and opens
    a channel. So an open run counts as busy only once it is *confirmed* (a CSM or
    a CRC-checked SACCH was decoded during it); its time so far is then credited
    retroactively. A run that closes unconfirmed is booked as noise instead.
    """

    SECOND_SLOTS = 60
    MINUTE_SLOTS = 24 * 60
    MAX_STEP_SEC = 1.0      # a stalled GUI poll is unobserved time, not airtime
    PENDING_LIMIT_SEC = 60  # unconfirmed time held back per run; older time is booked as noise
    STATE_VERSION = 1

    def __init__(self, channel_ids=()):
        self.reset(channel_ids)

    def reset(self, channel_ids):
        self.channel_ids = tuple(channel_ids)
        self._row = {channel_id: row for row, channel_id in enumerate(self.channel_ids)}
        n = len(self.channel_ids)
        self.sec_busy = np.zeros((n, self.SECOND_SLOTS))
        self.sec_seen = np.zeros(self.SECOND_SLOTS)
        self.sec_stamp = np.full(self.SECOND_SLOTS, -1, dtype=np.int64)
        self.min_busy = np.zeros((n, self.MINUTE_SLOTS))
        self.min_calls = np.zeros((n, self.MINUTE_SLOTS), dtype=np.int32)
        self.min_seen = np.zeros(self.MINUTE_SLOTS)
        self.min_stamp = np.full(self.MINUTE_SLOTS, -1, dtype=np.int64)
        self.min_noise = np.zeros((n, self.MINUTE_SLOTS))
        self._last = None
        self._open = set()
        self._confirmed = set()   # rows whose current run is confirmed
        self._pending = {}        # row -> deque of (second, piece) not yet credited
        self.started_at = None

    def _slot(self, stamps, length, index, *arrays):
        slot = index % length
        if stamps[slot] != index:
            stamps[slot] = index
            for array in arrays:
                array[..., slot] = 0
        return slot

    def pause(self):
        """The stack stopped: the time until the next update is not observed."""
        for channel_id in tuple(self._open):
            self._end_run(self._row[channel_id])
        self._last = None
        self._open = set()

    def _minute_slot(self, second):
        return self._slot(self.min_stamp, self.MINUTE_SLOTS, second // 60,
                          self.min_busy, self.min_calls, self.min_seen, self.min_noise)

    def _credit(self, row, second, piece, noise=False):
        """Book ``piece`` seconds of ``second`` (if its slots are still current) as busy or noise."""
        m = (second // 60) % self.MINUTE_SLOTS
        if self.min_stamp[m] != second // 60:
            return
        if noise:
            self.min_noise[row, m] += piece
            return
        self.min_busy[row, m] += piece
        s = second % self.SECOND_SLOTS
        if self.sec_stamp[s] == second:
            self.sec_busy[row, s] += piece

    def _end_run(self, row):
        for second, piece in self._pending.pop(row, ()):
            self._credit(row, second, piece, noise=True)
        self._confirmed.discard(row)

    def _confirm(self, row, now):
        self._confirmed.add(row)
        pending = self._pending.pop(row, ())
        for second, piece in pending:
            self._credit(row, second, piece)
        first = pending[0][0] if pending else math.floor(now)
        if self.min_stamp[(first // 60) % self.MINUTE_SLOTS] == first // 60:
            self.min_calls[row, (first // 60) % self.MINUTE_SLOTS] += 1

    def update(self, open_ids, now, confirmed_ids=None):
        """``open_ids``: channels receiving at wall time ``now``.

        ``confirmed_ids``: of those, the ones with a decoded CSM/SACCH right now
        (None = treat every open channel as confirmed).
        """
        open_ids = {channel_id for channel_id in open_ids if channel_id in self._row}
        confirmed_ids = open_ids if confirmed_ids is None else set(confirmed_ids) & open_ids
        if self.started_at is None:
            self.started_at = now
        if self._last is not None and now > self._last:
            # Split the step at second boundaries so each slot gets its own share.
            t, end = self._last, min(now, self._last + self.MAX_STEP_SEC)
            rows = [self._row[channel_id] for channel_id in self._open]
            while t < end:
                second = math.floor(t)
                piece = min(end, second + 1) - t
                self._slot(self.sec_stamp, self.SECOND_SLOTS, second, self.sec_busy, self.sec_seen)
                self.sec_seen[second % self.SECOND_SLOTS] += piece
                self.min_seen[self._minute_slot(second)] += piece
                for row in rows:
                    if row in self._confirmed:
                        self._credit(row, second, piece)
                    else:
                        pending = self._pending.setdefault(row, deque())
                        pending.append((second, piece))
                        while pending and second - pending[0][0] > self.PENDING_LIMIT_SEC:
                            self._credit(row, *pending.popleft(), noise=True)
                t += piece
        for channel_id in self._open - open_ids:
            self._end_run(self._row[channel_id])
        self._minute_slot(math.floor(now))
        for channel_id in confirmed_ids:
            row = self._row[channel_id]
            if row not in self._confirmed:
                self._confirm(row, now)
        self._open = open_ids
        self._last = now

    def save(self, path):
        """Write the minute history (atomic replace) so a restart keeps the statistics."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("wb") as handle:
            np.savez_compressed(handle, version=self.STATE_VERSION, channel_ids=np.array(self.channel_ids),
                                min_busy=self.min_busy, min_calls=self.min_calls, min_seen=self.min_seen,
                                min_stamp=self.min_stamp, min_noise=self.min_noise)
        tmp.replace(path)

    def load(self, path):
        """Restore a saved minute history taken with the same channel set; returns whether it did."""
        try:
            with np.load(path) as data:
                if int(data["version"]) != self.STATE_VERSION or tuple(data["channel_ids"]) != self.channel_ids:
                    return False
                arrays = {name: data[name] for name in ("min_busy", "min_calls", "min_seen", "min_stamp", "min_noise")}
        except (OSError, KeyError, ValueError):
            return False
        if arrays["min_busy"].shape != self.min_busy.shape:
            return False
        for name, value in arrays.items():
            setattr(self, name, value.astype(getattr(self, name).dtype))
        return True

    def loads(self, now, window_minutes=60):
        """ChannelLoad per channel over the last ``window_minutes`` (current minute included)."""
        current = math.floor(now) // 60
        indices = np.arange(current - window_minutes + 1, current + 1)
        slots = indices % self.MINUTE_SLOTS
        valid = self.min_stamp[slots] == indices
        seen = np.where(valid, self.min_seen[slots], 0.0)
        busy = np.where(valid, self.min_busy[:, slots], 0.0)
        calls = np.where(valid, self.min_calls[:, slots], 0).sum(axis=1)
        noise = np.where(valid, self.min_noise[:, slots], 0.0).sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            share = np.where(seen > 0, busy / np.where(seen > 0, seen, 1), np.nan)
        # Peak/low only over minutes watched for at least half their length,
        # so a partly observed minute does not set the extremes.
        judged = seen >= 30
        if not judged.any():
            judged = seen > 0
        second_indices = np.arange(math.floor(now) - self.SECOND_SLOTS + 1, math.floor(now) + 1)
        second_slots = second_indices % self.SECOND_SLOTS
        second_valid = self.sec_stamp[second_slots] == second_indices
        recent_seen = self.sec_seen[second_slots][second_valid].sum()
        recent_busy = self.sec_busy[:, second_slots][:, second_valid].sum(axis=1)
        total_seen = seen.sum()
        loads = []
        for row, channel_id in enumerate(self.channel_ids):
            if judged.any():
                masked = np.where(judged, share[row], np.nan)
                peak_at = int(np.nanargmax(masked))
                peak, low, peak_minute = float(masked[peak_at]), float(np.nanmin(masked)), float(indices[peak_at] * 60)
            else:
                peak = low = 0.0
                peak_minute = None
            loads.append(ChannelLoad(
                channel_id,
                float(recent_busy[row] / recent_seen) if recent_seen else 0.0,
                float(busy[row].sum() / total_seen) if total_seen else 0.0,
                peak, low, peak_minute, int(calls[row]), share[row],
                float(noise[row] / total_seen) if total_seen else 0.0))
        return loads


# --- the permit rules in C --------------------------------------------------------------------------------------
# PermitRule.parse / cells and load_rules / save_rules run in C
# (native_ui/src/permit_rules.c via core.ui.watch_logic) when protocol_core has them. The Python above stays as the
# reference: ``reference`` keeps it for the tests that compare the two.
class reference:
    channel_key = staticmethod(channel_key)
    parse = PermitRule.parse
    cells = PermitRule.cells
    evaluate = staticmethod(evaluate)
    load_rules = staticmethod(load_rules)
    save_rules = staticmethod(save_rules)
    call_log_row = staticmethod(call_log_row)
    parse_log_stamp = staticmethod(parse_log_stamp)
    read_call_log = staticmethod(read_call_log)
    OccupancyTracker = OccupancyTracker


def _use_native_rules():
    global load_rules, save_rules, call_log_row, read_call_log, OccupancyTracker
    try:
        from core.ui import watch_logic as native
    except ImportError:
        return
    if not native.permit_available():
        return
    PermitRule.parse = classmethod(lambda cls, *args, **kwargs: native.parse_rule(*args, **kwargs))
    PermitRule.cells = lambda self: native.rule_cells(self)
    load_rules, save_rules = native.load_permit_rules, native.save_permit_rules
    if native.log_available():   # the daily call log (native_ui/src/call_log.c)
        call_log_row, read_call_log = native.log_row, native.read_log
    if native.occupancy_available():   # the congestion tracker (native_ui/src/occupancy.c)
        OccupancyTracker = native.NativeOccupancyTracker
    # evaluate stays Python here: called for every live call at every poll, it costs 2.4 us in Python and 40 us through
    # ctypes (building the structs); the C evaluate (native.evaluate_call) is for the C++ controller, which has no marshalling.


_use_native_rules()
