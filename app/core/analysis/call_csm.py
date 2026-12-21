# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Which CSM (call-sign memory ID) each stretch of a recording belongs to.

Two calls on one channel can end up in one recording when the second starts right after the first.
The recording's header keeps only the last CSM it saw, so the earlier station is lost there. The edu
rows still note the CSM of every sync burst, with the frame it arrived before; reading them in order
shows where the station changed.
"""
from dataclasses import dataclass

# A sync burst's CSM comes with the count of bit errors found when it was read. A misread CSM differs
# from the real one by a digit or two and arrives with many errors (seen: 11, 17, 20); the real stations
# of merged calls were read with 9 or fewer. Unknown (None) is a clean read.
MAX_SYNC_ERRORS = 10


@dataclass(frozen=True)
class CsmSegment:
    csm: str
    start: int   # first frame (80 ms each) of the stretch
    end: int     # one past its last frame


def _reliable(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get('csm'), str) or not entry['csm']:
        return False
    if entry.get('crcOK') is False:
        return False
    errors = entry.get('errors')
    return errors is None or (isinstance(errors, int) and not isinstance(errors, bool) and errors <= MAX_SYNC_ERRORS)


def csm_segments(rows, max_errors=MAX_SYNC_ERRORS):
    """[CsmSegment] in time order, from the edu frame rows of a recording (in .t98raw order).

    Frames before the first readable CSM belong to the first station. Several CSMs noted before one
    frame are one burst read more than once: the one with the fewest errors counts. Empty when no
    sync burst carries a trustworthy CSM."""
    rows = list(rows or ())
    changes = []   # (frame, csm)
    for index, row in enumerate(rows):
        entries = [e for e in (row.get('sync') or ()) if _reliable(e) and (e.get('errors') or 0) <= max_errors] \
            if isinstance(row, dict) else []
        if not entries:
            continue
        best = min(entries, key=lambda e: e.get('errors') or 0)['csm']   # ties: the first one read
        if not changes or changes[-1][1] != best:
            changes.append((index, best))
    if not changes:
        return []
    segments = []
    for number, (start, csm) in enumerate(changes):
        end = changes[number+1][0] if number+1 < len(changes) else len(rows)
        segments.append(CsmSegment(csm, 0 if number == 0 else start, end))
    return segments


def distinct_stations(segments):
    """The CSMs in order of first appearance."""
    seen = []
    for segment in segments:
        if segment.csm not in seen:
            seen.append(segment.csm)
    return seen


def describe(segments, aliases=None, seconds_per_frame=.08):
    """One line for the recording's info: ``CSM 201490001（名前） 0.0〜1.0秒 → CSM … ``. Empty for one station."""
    if len(distinct_stations(segments)) < 2:
        return ''
    aliases = aliases or {}
    parts = []
    for segment in segments:
        name = aliases.get(segment.csm)
        label = f"{segment.csm}（{name}）" if name else segment.csm
        parts.append(f"{label} {segment.start*seconds_per_frame:.1f}〜{segment.end*seconds_per_frame:.1f}秒")
    return 'CSM切替: ' + ' → '.join(parts)


def suspected_switches(rows, segments=(), tolerance=3):
    """Frames where the station may have changed although no CSM was read there.

    A transmission ends with a run of frames whose RICH M is 5; the next station's sync burst follows.
    In a recording with a CSM switch the run sits one frame before the switch (seen: runs at frames 12
    and 39, CSM changes at 13 and 40). A run at the very end of the recording is only its own end. The
    frame after each inner run is returned, except where a read CSM already shows a switch (within
    ``tolerance`` frames), so a missed sync burst does not hide that someone else spoke."""
    rows = list(rows or ())
    found = []
    index = 0
    while index < len(rows):
        if _end_mark(rows[index]):
            start = index
            while index < len(rows) and _end_mark(rows[index]):
                index += 1
            if index < len(rows):   # a run reaching the end of the recording is that recording's own end
                found.append(index)
        else:
            index += 1
    known = [segment.start for segment in segments][1:]
    return [frame for frame in found if all(abs(frame - boundary) > tolerance for boundary in known)]


def _end_mark(row):
    rich = row.get('rich') if isinstance(row, dict) else None
    return isinstance(rich, dict) and rich.get('M') == 5


def describe_suspected(frames, seconds_per_frame=.08):
    """One line for the recording's info, or '' when there is none."""
    if not frames:
        return ''
    return '送信終了の印の後(局切替の疑い・CSM未取得): ' + '、'.join(f"{frame*seconds_per_frame:.1f}秒" for frame in frames)
