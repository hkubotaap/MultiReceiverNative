# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Whether a call's opening sync burst (PICH, which carries the CSM) was received.

The protocol service notes each sync burst and hands the notes to the next voice
burst of the channel; the recording keeps them in its edu (the first frame row
always has a "sync" list). When a recording is kept, one summary line also goes
to ``monitor/sync_<YYYY-MM-DD>.jsonl``, which the usage monitor's 通話の頭 tab
reads (opening every edu would take about a minute per day of recordings).
Those logs are cleaned up with the usage logs (データ整理 → 利用監視ログ).

Classes of a recording, by what preceded its first voice frame:
  csm       a sync burst with RICH parity and PICH CRC OK (the CSM is known)
  crc_fail  a sync burst with RICH parity OK whose PICH failed its CRC
  noise     only detections with bad RICH parity (noise matched the sync word)
  none      nothing (the opening sync burst was missed, or never sent)
"""
import collections
import json
import os
import time
from pathlib import Path

KINDS = ("csm", "crc_fail", "noise", "none")
LABELS = {"csm": "CSM取得", "crc_fail": "CRC不合格", "noise": "雑音のみ", "none": "同期バーストなし"}
LOG_DIRECTORY = "monitor"
LOG_PREFIX = "sync_"


def classify(entries):
    entries = entries if isinstance(entries, list) else []
    if any(isinstance(e, dict) and e.get("parityOK") and e.get("crcOK") for e in entries):
        return "csm"
    if any(isinstance(e, dict) and e.get("parityOK") for e in entries):
        return "crc_fail"
    return "noise" if entries else "none"


def best_errors(entries):
    """Fewest PICH corrections among the sync bursts with RICH parity OK, or None."""
    values = [e["errors"] for e in entries or ()
              if isinstance(e, dict) and e.get("parityOK") and isinstance(e.get("errors"), int)]
    return min(values) if values else None


def log_path(data_dir, wall_time):
    day = time.strftime("%Y-%m-%d", time.localtime(wall_time))
    return Path(data_dir) / LOG_DIRECTORY / f"{LOG_PREFIX}{day}.jsonl"


def opening_entries(first_entries, later_entries):
    """The call's opening sync bursts: those before its first frame, plus the ones the
    RF backend's 通話の頭の同期バースト探し found only at a later frame ("lookback")."""
    first = list(first_entries) if isinstance(first_entries, list) else []
    late = [e for e in later_entries or () if isinstance(e, dict) and e.get("lookback")]
    return first + late


def summary_record(started, frequency, csm, first_entries, later_entries, seconds):
    """The log line of one kept recording."""
    opening = opening_entries(first_entries, later_entries)
    return {"t": round(float(started), 3), "freq": int(frequency), "csm": csm or "",
            "kind": classify(opening), "errors": best_errors(opening),
            "mid": sum(1 for e in later_entries or () if isinstance(e, dict) and e.get("parityOK")),
            "mid_csm": classify(later_entries) == "csm", "sec": round(float(seconds), 2)}


def append(data_dir, record):
    path = log_path(data_dir, record["t"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")


_cache = {}   # path -> ((size, mtime_ns), records): a day's log is parsed again only when it grew


def _read_log(path, stamp):
    cached = _cache.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    records = []
    try:
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("kind") in KINDS:
                    records.append(record)
    except OSError:
        return []
    _cache[path] = (stamp, records)
    return records


def log_files(data_dir, since):
    """[(path, (size, mtime_ns))] of the summary logs from the day of ``since`` on."""
    folder = Path(data_dir) / LOG_DIRECTORY
    first_day = time.strftime("%Y-%m-%d", time.localtime(since))
    try:
        entries = [entry for entry in os.scandir(folder)
                   if entry.name.startswith(LOG_PREFIX) and entry.name.endswith(".jsonl")
                   and entry.name[len(LOG_PREFIX):-len(".jsonl")] >= first_day]
        return sorted((entry.path, (entry.stat().st_size, entry.stat().st_mtime_ns)) for entry in entries)
    except OSError:
        return []


def read_since(data_dir, since):
    """Records of the summary logs with t >= since (wall time), oldest first."""
    return [record for path, stamp in log_files(data_dir, since)
            for record in _read_log(path, stamp) if record.get("t", 0) >= since]


def summarize(records):
    """(overall Counter of kinds, {frequency: Counter of kinds}, mid-call counts)."""
    overall = collections.Counter()
    by_frequency = collections.defaultdict(collections.Counter)
    mid = collections.Counter()
    for record in records:
        overall[record["kind"]] += 1
        by_frequency[record.get("freq", 0)][record["kind"]] += 1
        if record.get("mid"):
            mid["calls"] += 1
            mid["csm"] += bool(record.get("mid_csm"))
    return overall, dict(by_frequency), mid
