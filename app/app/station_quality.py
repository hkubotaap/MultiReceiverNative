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
"""Reception quality per station (CSM), to compare antenna or placement changes.

During each call the usage monitor stores cumulative missing/voice/FEC counts
and the channel's mean level above the noise floor. SACCH CRC is auxiliary.
Counters, rather than averages of polling snapshots, go into its daily log
(``monitor/usage_YYYY-MM-DD.csv``). This module reads those logs back per
CSM over a time range, and measures the live levels for the GUI.
"""
import csv
from dataclasses import dataclass, field
import io
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np

from app.usage_monitor import call_from_log_row
from core.audio.reception_quality import quality_percent


class QualityPoint(NamedTuple):
    start: float
    level: float | None
    crc: float | None
    label: str
    data: bool
    received: int | None = None
    lost: int | None = None
    loss_unknown: int | None = None
    voice: int | None = None
    fec_bad: int | None = None
    unknown: int | None = None
    fec_unknown: int | None = None
    max_gap_ms: int | None = None
    csm: str | None = None


def _decoded_row(row):
    """Whether a log row is worth keeping: a CSM, or (CSM不明) a SACCH CRC above 0 or a UC.

    A CSM不明 opening with neither is noise mistaken for a sync word (most of a day's
    rows), so it is dropped before parsing.
    """
    if len(row) <= 4:
        return False
    if row[4]:
        return True
    return bool(row[6]) or (len(row) > 13 and row[13] not in ("", "0"))


def point_reception(point):
    if len(point) < 13 or point[5] is None:
        return None
    return dict(zip(("received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown", "max_gap_ms"), point[5:13]))


def point_metric(point, metric):
    if metric == "crc":
        return point[2]
    q = point_reception(point)
    if not q:
        return None
    if metric == "loss":
        return 100 * q["lost"] / (q["received"] + q["lost"]) if q["received"] and not q["loss_unknown"] else None
    if metric == "fec":
        return 100 * q["fec_bad"] / q["voice"] if q["voice"] and not q["fec_unknown"] else None
    return quality_percent(q)


@dataclass
class StationQuality:
    csm: str
    points: list = field(default_factory=list)   # QualityPoint; first five fields retain the old API

    @property
    def calls(self):
        return len(self.points)

    @property
    def last(self):
        return max(point[0] for point in self.points) if self.points else None

    @property
    def level_db(self):
        values = [point[1] for point in self.points if point[1] is not None]
        return float(np.mean(values)) if values else None

    @property
    def crc_percent(self):
        values = [point[2] for point in self.points if point[2] is not None]
        return float(np.mean(values)) if values else None

    def _aggregate(self, kind):
        samples = [point_reception(p) for p in self.points if point_metric(p, kind) is not None]
        if not samples:
            return None
        totals = {key: sum(q[key] for q in samples) for key in ("received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown")}
        if kind == "loss":
            return 100 * totals["lost"] / (totals["received"] + totals["lost"])
        if kind == "fec":
            return 100 * totals["fec_bad"] / totals["voice"]
        return quality_percent(totals)

    @property
    def loss_percent(self):
        return self._aggregate("loss")

    @property
    def fec_percent(self):
        return self._aggregate("fec")

    @property
    def valid_percent(self):
        return self._aggregate("valid")

    @property
    def max_gap_ms(self):
        values = [p[12] for p in self.points if point_metric(p, "loss") is not None]
        return max(values) if values else None

    @property
    def measured_calls(self):
        return sum(point_metric(p, "loss") is not None for p in self.points)


class QualityLog:
    """Daily usage logs read back per CSM.

    Today's log grows all day (a busy day had 48k rows, ~1 s to parse), so each
    file is read incrementally: only complete lines appended since the last
    read. Calls without a CSM are kept only when something was decoded (see
    ``_decoded_row``): they count per channel, not per station.
    """

    def __init__(self, log_dir_of):
        self.log_dir_of = log_dir_of
        self._cache = {}   # path -> (bytes consumed, calls with a CSM)
        self._identities = {}

    def _calls(self, path):
        try:
            stamp = path.stat()
            size = stamp.st_size
        except OSError:              # deleted (データ整理): a new file of that name starts over
            self._cache.pop(path, None)
            self._identities.pop(path, None)
            return []
        offset, calls = self._cache.get(path, (0, []))
        if size < offset or self._identities.get(path) != stamp.st_ino:
            offset, calls = 0, []
        self._identities[path] = stamp.st_ino
        if size > offset:
            try:
                with path.open("rb") as handle:
                    handle.seek(offset)
                    chunk = handle.read(size - offset)
            except OSError:
                return calls
            end = chunk.rfind(b"\n") + 1     # a half-written last line is read next time
            text = chunk[:end].decode("utf-8-sig" if offset == 0 else "utf-8", errors="replace")
            # Noise rows are skipped before they are parsed into calls.
            rows = filter(_decoded_row, csv.reader(io.StringIO(text, newline="")))
            new = [call for call in map(call_from_log_row, rows) if call is not None]
            offset, calls = offset + end, calls + new
            self._cache[path] = (offset, calls)
        return calls

    def stations(self, since, until=None):
        """``{csm: StationQuality}`` for calls starting in [since, until]."""
        return self._grouped(since, until, lambda call: call.csm)

    def channels(self, since, until=None):
        """``{channel label: StationQuality}``, CSM不明 calls included (``StationQuality.csm`` holds the label)."""
        return self._grouped(since, until, lambda call: call.channel_label)

    def _grouped(self, since, until, key_of):
        until = time.time() if until is None else until
        folder = Path(self.log_dir_of())
        stations = {}
        day = since - since % 86400 - 86400   # local-time file names: look one day either side
        while day <= until + 86400:
            path = folder / f"usage_{time.strftime('%Y-%m-%d', time.localtime(day))}.csv"
            for call in self._calls(path):
                key = key_of(call)
                if not key or not since <= call.started <= until:
                    continue
                station = stations.setdefault(key, StationQuality(key))
                q = call.reception or {}
                station.points.append(QualityPoint(call.started, call.level_db, call.crc_percent, call.channel_label, call.data,
                    *(q.get(name) for name in ("received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown", "max_gap_ms")),
                    call.csm))
            day += 86400
        for station in stations.values():
            station.points = sorted(set(station.points), key=lambda point: point[0])
        return stations


class ChannelLevels:
    """Each channel's level above the noise floor from the latest published spectrum."""

    def __init__(self):
        self._sequence = None
        self._levels = {}

    def levels(self, spectrum_state, columns):
        """``{channel_id: dB above floor}``; empty without a spectrum (e.g. frame-relay client)."""
        if not spectrum_state or not columns:
            return {}
        sequence = spectrum_state.get("seq")
        if sequence == self._sequence and self._levels:
            return self._levels
        from core.rf.spectrum import channel_levels, decode
        try:
            db, center, rate = decode(spectrum_state)
        except ValueError:
            return {}
        columns = [col for col in columns if col.frequency_hz]
        if not columns:
            return {}
        values = channel_levels(db, center, rate, [col.frequency_hz for col in columns])
        floor = float(np.median(values))
        self._sequence = sequence
        self._levels = {col.channel_id: float(value - floor) for col, value in zip(columns, values)}
        return self._levels
