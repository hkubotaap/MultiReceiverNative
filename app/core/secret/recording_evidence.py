# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Stamped, bounded FEC evidence shared by library search and diagnostics."""
from collections import OrderedDict
from concurrent.futures import CancelledError
from dataclasses import dataclass
import os
import threading

import numpy as np

from core.analysis.recording_quality import allocation, gap_values, load_rows, summarize_rows
from vendor.ambe2 import bitio

EVIDENCE_VERSION = 1


def checkpoint(cancelled):
    if cancelled and cancelled():
        raise CancelledError()


def file_stamp(path):
    if not path:
        return None
    try:
        stat = os.stat(path)
        return stat.st_size, stat.st_mtime_ns
    except OSError:
        return None


class VerificationFrames(list):
    """Raw voice runs; decoder/pitch continuity must restart at boundaries."""
    def __init__(self):
        super().__init__()
        self.boundaries = {0}


@dataclass(frozen=True)
class VoiceRun:
    start: int
    stop: int
    bits: np.ndarray


class RecordingEvidence:
    def __init__(self, frames, rows, malformed=0, *, path=None, raw_stamp=None, edu_stamp=None):
        self.frames = tuple(tuple(burst) for burst in frames)
        self.all_rows, self.malformed = tuple(rows), malformed
        self.rows = tuple(r for r in rows if r.get("type") == "frame" and r.get("F") == 1)
        self.summary = summarize_rows(rows, malformed)
        self.aligned = not malformed and len(self.rows) == len(self.frames) and bool(self.frames)
        self.path, self.raw_stamp, self.edu_stamp = path, raw_stamp, edu_stamp
        self.loss_pct, self.max_gap_ms = gap_values(self.summary, len(self.frames))
        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._fec = {}
        self._bits = {}
        self._scanned = set()
        self._cursor = len(self.frames)
        self._boundaries = set(getattr(frames, "boundaries", ()))

    def fec(self, index, block):
        """Return (native FEC report, soft status), decoding each block once."""
        with self._lock:
            key = index, block
            if key in self._fec:
                return self._fec[key]
            raw = self.frames[index][block]
            words = bitio.dibit36_to_c(raw)
            report, soft_status = bitio.fec_decode(words), None
            if self.aligned:
                try:
                    soft = bytes.fromhex((self.rows[index].get("soft_fec") or {}).get("blocks", ""))
                    if len(soft) == 36:
                        try:
                            report = bitio.soft_fec_decode(words, bitio.dibit36_to_c(soft[block * 9:block * 9 + 9]))
                            soft_status = "used"
                        except (ValueError, TypeError):
                            soft_status = "rejected"
                except (ValueError, TypeError, AttributeError):
                    pass
            self._fec[key] = report, soft_status
            return self._fec[key]

    @staticmethod
    def bad(report):
        return bool(report.failure or report.e0 >= 4 or (report.e0 >= 2 and report.e0 + report.e1 >= 6))

    def scan(self, count=64, *, cancelled=None, progress=None):
        """Inspect recent bursts first; a cancellation checkpoint per burst."""
        while not self._scan_lock.acquire(timeout=.02):
            checkpoint(cancelled)
        try:
            target = max(0, self._cursor - count)
            while self._cursor > target:
                checkpoint(cancelled)
                index = self._cursor - 1
                burst = self.frames[index]
                bits = None
                if len(burst) == 4:
                    reports = [self.fec(index, block)[0] for block in range(4)]
                    roles = allocation(self.rows[index]) if self.aligned else ["unknown"] * 4
                    if roles == ["voice"] * 4 and not any(self.bad(r) for r in reports):
                        packed = b"".join(bitio.info49_to_t49(bitio.u_to_info49(r.u)) for r in reports)
                        bits = np.unpackbits(np.frombuffer(packed, dtype=np.uint8).reshape(4, 7), axis=1)[:, :49]
                        bits.setflags(write=False)
                with self._lock:
                    if bits is not None:
                        self._bits[index] = bits
                    self._scanned.add(index)
                    self._cursor = index
                if progress and (len(self._scanned) % 16 == 0 or self.complete):
                    progress(len(self._scanned), len(self.frames))
            checkpoint(cancelled)
        finally:
            self._scan_lock.release()
        return self

    @property
    def complete(self):
        return self._cursor == 0

    def runs(self):
        runs, indices = [], []
        with self._lock:
            scanned, decoded = sorted(self._scanned), dict(self._bits)
        for index in scanned:
            row = self.rows[index] if self.aligned else {}
            gap = (index in self._boundaries or not indices or index != indices[-1] + 1
                   or type(row.get("missed")) is not int or row["missed"] != 0)
            if (gap or index not in decoded) and indices:
                values = np.stack([decoded[i] for i in indices])
                values.setflags(write=False)
                runs.append(VoiceRun(indices[0], indices[-1] + 1, values))
                indices = []
            if index in decoded:
                indices.append(index)
        if indices:
            values = np.stack([decoded[i] for i in indices])
            values.setflags(write=False)
            runs.append(VoiceRun(indices[0], indices[-1] + 1, values))
        return tuple(runs)

    def blocks(self, limit=8):
        runs, blocks = self.runs(), []
        for run in reversed(runs):
            end = len(run.bits)
            while end >= 5:
                blocks.append(run.bits[end - 5:end].reshape(20, 49))
                end -= 5
        if len(blocks) < 2:
            if not any(len(run.bits) >= 4 for run in runs):
                return []
            return [run.bits.reshape(-1, 49) for run in reversed(runs)]
        if len(blocks) > limit:
            # Separate windows across the inspected audio, including its older
            # part. A silent/damaged tail must not monopolise every retry.
            blocks = [blocks[i] for i in np.linspace(0, len(blocks) - 1, limit, dtype=int)]
        return blocks

    def verification_frames(self, limit=64):
        result = VerificationFrames()
        windows = []
        for run in reversed(self.runs()):
            stop = run.stop
            while stop > run.start:
                start = max(run.start, stop - 16)
                windows.append((start, stop))
                stop = start
        if sum(stop - start for start, stop in windows) > limit:
            selected = list(np.linspace(0, len(windows) - 1, min(4, len(windows)), dtype=int))
            selected += [i for i in range(len(windows)) if i not in selected]
            windows = [windows[i] for i in selected]
        for start, stop in windows:
            count = min(stop - start, limit - len(result))
            if count <= 0:
                break
            result.boundaries.add(len(result))
            result.extend(self.frames[stop - count:stop])
        return result

    def metrics(self):
        with self._lock:
            runs = self.runs()
            scanned, reports = tuple(self._scanned), dict(self._fec)
            good_bursts, complete = len(self._bits), self.complete
        good20 = voice20 = 0
        for index in scanned:
            roles = allocation(self.rows[index]) if self.aligned else ["unknown"] * 4
            for block, role in enumerate(roles):
                voice20 += role == "voice"
                if role == "voice" and (index, block) in reports:
                    good20 += not self.bad(reports[index, block][0])
        return dict(scanned=len(scanned), total=len(self.frames), aligned=self.aligned,
                    complete=complete, good_frames20=good20, voice_frames20=voice20,
                    good_bursts80=good_bursts, longest_run80=max((len(r.bits) for r in runs), default=0),
                    model_blocks=sum(len(r.bits) // 5 for r in runs), loss_pct=self.loss_pct)


class EvidenceCache:
    def __init__(self, limit=12):
        self.limit = limit
        self._entries = OrderedDict()
        self._lock = threading.Lock()

    def get(self, path, edu_path=None, *, frames=None, raw_stamp=None, cancelled=None):
        checkpoint(cancelled)
        absolute = os.path.abspath(path)
        before = file_stamp(path), file_stamp(edu_path)
        if before[0] is None or raw_stamp is not None and before[0] != tuple(raw_stamp):
            raise ValueError("録音が更新されました。選択し直してください。")
        identity = absolute, os.path.abspath(edu_path) if edu_path else None, before, EVIDENCE_VERSION
        with self._lock:
            entry = self._entries.get(identity)
            if entry is not None:
                self._entries.move_to_end(identity)
                return entry
        if frames is None:
            from post_decode import read_raw
            frames = read_raw(path)[1]
        rows, malformed = load_rows(edu_path, cancelled=cancelled) if edu_path else ([], 0)
        checkpoint(cancelled)
        if before != (file_stamp(path), file_stamp(edu_path)):
            raise ValueError("録音または付随記録が更新されました。選択し直してください。")
        entry = RecordingEvidence(frames, rows, malformed, path=absolute,
                                  raw_stamp=before[0], edu_stamp=before[1])
        with self._lock:
            entry = self._entries.setdefault(identity, entry)
            self._entries.move_to_end(identity)
            while len(self._entries) > self.limit:
                self._entries.popitem(last=False)
        return entry
