# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Read-only diagnostics for recorded RALCWI packets; never AMBE FEC or key search."""
from collections import Counter
from pathlib import Path
import struct

from core.protocol.voice_codec import RALCWI


def privacy_control(row):
    """Known DJ-DP10 secondary control signatures, scoped to recorded RALCWI.

    User-labelled 2026-11-03 bench calls: 06:36:51 CH16/code32767 has
    MsgType10/UC0/Maker101; 06:50:49 CH15/plain has Maker117. Their
    primary CallStat remains zero. This is a display hint for this observed
    format, not a new interpretation of other MsgType10 messages or a cipher.
    The caller requires repeated, nonconflicting observations.
    """
    control, rich = row.get("sacch") or {}, row.get("rich") or {}
    if (row.get("type") != "frame" or row.get("F") != 1 or row.get("codec") != RALCWI
            or rich.get("parityOK") is not True or rich.get("M") != 3
            or control.get("crcOK") is not True or control.get("msgType") != 10
            or control.get("callStat") != 0 or control.get("userCode") != 0):
        return None
    maker = control.get("makerCode")
    return True if maker == 101 else False if maker == 117 else None


def read_frames(path):
    """Four 9-byte blocks per 80ms packet, without invoking an AMBE reader."""
    data = Path(path).read_bytes()
    if (len(data) < 52 or data[:8] != b"T98RAW03" or data[49] != 1
            or struct.unpack_from("<II", data, 24) != (4, 9) or (len(data) - 52) % 36):
        raise ValueError("RALCWIの4×9byte形式の録音として読めません。")
    return [[data[pos + b:pos + b + 9] for b in range(0, 36, 9)] for pos in range(52, len(data), 36)]


def inspect_privacy(raw_path, edu_path, cancelled=None):
    """Summarize recorded privacy evidence and empirical packet checks."""
    from concurrent.futures import CancelledError
    from core.analysis.recording_quality import load_rows

    frames = read_frames(raw_path)
    rows, malformed = load_rows(edu_path, cancelled)
    analysis = analyze_frames(frames, rows, malformed, cancelled)
    if analysis is None:
        raise CancelledError()
    evidence = Counter(privacy_control(row) for row in rows)
    hint = analysis["summary"]["rsec"] if analysis["aligned"] else None
    counts = analysis["counts"]
    checked = counts.get("packet_checked", 0)
    return {
        "recording": Path(raw_path).name,
        "codec": RALCWI,
        "privacy": {True: "secret", False: "plain", None: "unknown"}[hint],
        "secondary_control": {"secret": evidence[True], "plain": evidence[False]},
        "raw_edu_aligned": analysis["aligned"],
        "packets": len(frames),
        "packet_checked": checked,
        "packet_passed": checked - counts.get("packet_bad", 0),
        "packet_check_error": analysis["packet_check_error"],
        "key_recovered": False,
    }


def analyze_frames(frames, rows, malformed=0, cancelled=None):
    """Loss, empirical packet checks and recorded actions on the full timeline.

    The 96 empirical checks cover only part of the packet. Their failure rate
    is neither an AMBE FEC failure rate nor a bit error rate or audio score.
    """
    from core.analysis.recording_quality import ACTION_BAD, ACTION_VALID, allocation, gap_values, missed_value, summarize_rows

    summary = summarize_rows(rows, malformed)
    traffic = [r for r in rows if r.get("type") == "frame" and r.get("F") == 1]
    aligned = (bool(frames) and len(traffic) == len(frames) and not malformed
               and all(r.get("codec") in (None, RALCWI) for r in traffic))
    loss, gap = gap_values(summary, len(frames))
    result = dict(codec=RALCWI, summary=summary, aligned=aligned, loss_pct=loss, max_gap_ms=gap,
                  runs=[], counts={}, fec_pct=None, packet_check_pct=None, packet_check_error=None,
                  action_pct=None, max_action_ms=None, timeline_complete=loss is not None,
                  wav_key_restored=False)
    if not aligned:
        return result
    if cancelled and cancelled():
        return None
    try:
        from core.audio.ralcwi_synth import model
        checker = model()
    except (ImportError, OSError, ValueError) as exc:
        checker = None
        result["packet_check_error"] = str(exc)
    runs, counts, position, bad_run, max_bad = [], Counter(), 0, 0, 0

    def emit(state, length=1):
        nonlocal position
        if runs and runs[-1][2] == state:
            runs[-1] = (runs[-1][0], position + length, state)
        else:
            runs.append((position, position + length, state))
        position += length
        counts[state] += length

    for index, (blocks, row) in enumerate(zip(frames, traffic)):
        if cancelled and cancelled():
            return None
        missed = missed_value(row)
        if index and missed:
            emit("missing", missed * 4)
            bad_run = 0
        if len(blocks) != 4 or any(not isinstance(b, bytes) or len(b) != 9 for b in blocks):
            raise ValueError("品質解析には4×9byteの録音が必要です。")
        roles = allocation(row)
        if roles != ["voice"] * 4:
            for role in roles:
                emit("nonvoice" if role == "nonvoice" else "unknown")
            bad_run = 0
            continue
        counts["voice_blocks"] += 4
        bad = None
        if checker is not None:
            bad = not checker.check_ok(checker.bits(b"".join(blocks)))
            counts["packet_checked"] += 1
            counts["packet_bad"] += bad
        diagnostic = row.get("playback") or {}
        actions = diagnostic.get("actions") if isinstance(diagnostic, dict) else None
        valid_actions = (isinstance(actions, list) and len(actions) == 4
                         and all(isinstance(a, str) and a in ACTION_VALID for a in actions))
        for block in range(4):
            action_bad = False
            # Legacy RALCWI rows always wrote UNAVAILABLE, even when a radio WAV
            # or test synthesis existed. This is no measurement of either audio.
            if valid_actions and actions[block] == "UNAVAILABLE":
                counts["unavailable"] += 1
                bad_run = 0
            elif valid_actions and actions[block] != "NONVOICE":
                counts["action_known"] += 1
                action_bad = actions[block] in ACTION_BAD
                counts["action_bad"] += action_bad
                counts["forced_mute"] += actions[block] == "FORCED_MUTE"
                bad_run = bad_run + 1 if action_bad else 0
                max_bad = max(max_bad, bad_run)
            else:
                bad_run = 0
            emit("ralcwi_bad" if bad else "unknown" if bad is None else
                 "suppressed" if action_bad else "received")
    nvoice, naction, checked = counts["voice_blocks"], counts["action_known"], counts["packet_checked"]
    result.update(runs=runs, counts=dict(counts), duration_ms=position * 20,
                  packet_check_pct=100 * counts["packet_bad"] / checked if checked else None,
                  action_pct=100 * counts["action_bad"] / naction if nvoice and naction == nvoice else None,
                  max_action_ms=max_bad * 20 if nvoice and naction == nvoice else None)
    return result
