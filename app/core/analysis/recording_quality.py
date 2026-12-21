# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Recording diagnostics on the recorded timeline, never a perceptual score."""
from collections import Counter
import json

from core.protocol.voice_codec import ENHANCED_SECRET_MSG_TYPE, VOICE_CONTROL_MSG_TYPES
from core.analysis.ralcwi_recording import privacy_control


GAP_FIELDS = ("bursts", "lost", "max_missed", "missed_unknown", "malformed")
ACTION_BAD = {"REPEAT", "MUTED", "FORCED_MUTE", "UNAVAILABLE"}
ACTION_VALID = ACTION_BAD | {"VOICE", "SILENCE", "TONE", "ZERO_TONE", "NONVOICE"}


def load_rows(path, cancelled=None):
    rows, malformed = [], 0
    with open(path, encoding="utf-8-sig") as stream:
        for line in stream:
            if cancelled and cancelled():
                from concurrent.futures import CancelledError
                raise CancelledError()
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if not isinstance(row, dict):
                malformed += 1
            elif row.get("type") != "header":
                rows.append(row)
    return rows, malformed


def missed_value(row):
    value = row.get("missed")
    return value if type(value) is int and value >= 0 else None


def summarize_rows(rows, malformed=0):
    tot = okc = okp = voice = traffic = bursts = lost = maximum = unknown = 0
    users, makers = Counter(), Counter()
    states, enhanced = Counter(), 0      # CallStat of trusted voice control; MsgType 2 = 拡張秘話
    ralcwi_states = Counter()
    for row in rows:
        ralcwi_state = privacy_control(row)
        if ralcwi_state is not None:
            ralcwi_states[ralcwi_state] += 1
        tot += 1
        sacch, rich = row.get("sacch") or {}, row.get("rich") or {}
        crc, parity = bool(sacch.get("crcOK")), bool(rich.get("parityOK"))
        okc += crc
        okp += parity
        if row.get("F") == 1:
            missed = missed_value(row)
            unknown += missed is None
            if bursts and missed is not None:
                lost += missed
                maximum = max(maximum, missed)
            bursts += 1
            if parity:
                traffic += 1
                voice += rich.get("M") in (1, 2, 3)
                if crc and sacch.get("msgType", 0) in VOICE_CONTROL_MSG_TYPES:
                    if sacch.get("callStat") in (0, 1):
                        states[sacch["callStat"]] += 1
                        enhanced += sacch.get("msgType") == ENHANCED_SECRET_MSG_TYPE and sacch["callStat"] == 1
                    for key, counts in (("userCode", users), ("makerCode", makers)):
                        value = sacch.get(key)
                        if type(value) is int and value >= 0:
                            counts[value] += 1
    return {"tot": tot, "okc": okc, "okp": okp, "voice": voice, "traffic": traffic,
            "uc": users.most_common(1)[0][0] if users else None,
            "mk": makers.most_common(1)[0][0] if makers else None,
            # the call's secret state from its trusted control (the RAW header keeps 不明 for calls
            # recorded before MsgType 2 was trusted), and whether it is signalled as 拡張秘話
            "sec": (states[1] > states[0]) if states else None,
            "ext": bool(states and states[1] > states[0] and 2*enhanced > states[1]),
            "rsec": (next(iter(ralcwi_states)) if len(ralcwi_states) == 1
                     and sum(ralcwi_states.values()) >= 2 else None),
            "crc_pct": 100 * okc / tot if tot else None, "bursts": bursts,
            "lost": lost, "max_missed": maximum, "missed_unknown": unknown, "malformed": malformed}


def parse_summary(path):
    try:
        return summarize_rows(*load_rows(path))
    except (OSError, UnicodeError, TypeError, AttributeError):
        return None


def gap_values(summary, expected_frames=None):
    """None means unmeasurable, including old logs and unaligned side data."""
    if not summary or not summary.get("bursts"):
        return None, None
    if summary.get("missed_unknown", 1) or summary.get("malformed", 1):
        return None, None
    if expected_frames is not None and summary["bursts"] != expected_frames:
        return None, None
    return (100 * summary["lost"] / (summary["bursts"] + summary["lost"]),
            80 * summary["max_missed"])


def allocation(row):
    rich = row.get("rich") or {}
    mode = rich.get("M")
    if rich.get("parityOK") is not True or type(mode) is not int or mode not in (0, 1, 2, 3, 4):
        return ["unknown"] * 4
    return ["voice" if mode in ((2, 3) if block < 2 else (1, 3)) else "nonvoice" for block in range(4)]


def analyze_frames(frames, rows, malformed=0, cancelled=None, evidence=None):
    """FEC only: no synthesis, key guesses, AGC, or omission of missing time.

    Runs are (start20, end20, state). Large recorded gaps stay compact.
    FEC uses valid recorded soft codewords when possible, hard fallback otherwise.
    """
    from vendor.ambe2 import bitio
    from vendor.ambe2.decoder import InputInvalid

    summary = summarize_rows(rows, malformed)
    traffic = [r for r in rows if r.get("type") == "frame" and r.get("F") == 1]
    aligned = len(traffic) == len(frames) and not malformed and bool(frames)
    loss_pct, gap_ms = gap_values(summary, len(frames))
    result = {"summary": summary, "aligned": aligned, "loss_pct": loss_pct,
              "wav_key_restored": any((r.get("playback") or {}).get("key_restored") for r in traffic),
              "max_gap_ms": gap_ms, "runs": [], "counts": {}, "fec_pct": None,
              "action_pct": None, "max_action_ms": None, "timeline_complete": loss_pct is not None}
    if not aligned:
        return result
    runs, counts, position, bad_run, max_bad = [], Counter(), 0, 0, 0

    def emit(state, length=1):
        nonlocal position
        if runs and runs[-1][2] == state and runs[-1][1] == position:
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
            bad_run = 0  # recorded-action runs are separate from missing-slot runs
        soft = b""
        try:
            soft = bytes.fromhex((row.get("soft_fec") or {}).get("blocks", ""))
        except (ValueError, TypeError, AttributeError):
            pass
        diagnostic = row.get("playback") or {}
        actions = diagnostic.get("actions") if isinstance(diagnostic, dict) else None
        actions_valid = (isinstance(actions, list) and len(actions) == 4
                         and all(isinstance(a, str) and a in ACTION_VALID for a in actions))
        if len(blocks) != 4:
            raise ValueError("品質解析には4×9byteの録音が必要です。")
        for block, role in enumerate(allocation(row)):
            if role != "voice":
                emit(role)
                bad_run = 0
                continue
            raw = blocks[block]
            if not isinstance(raw, bytes) or len(raw) != 9:
                emit("unknown")
                bad_run = 0
                continue
            if evidence is not None:
                report, soft_status = evidence.fec(index, block)
                if soft_status:
                    counts["soft_" + soft_status] += 1
            else:
                words = bitio.dibit36_to_c(raw)
                report = bitio.fec_decode(words)
            if evidence is None and len(soft) == 36:
                try:
                    report = bitio.soft_fec_decode(words, bitio.dibit36_to_c(soft[block * 9:block * 9 + 9]))
                    counts["soft_used"] += 1
                except (InputInvalid, ValueError, TypeError):
                    counts["soft_rejected"] += 1
            counts["voice_blocks"] += 1
            counts["fec_distance_nonzero"] += bool(report.e0 or report.e1)
            bad = bool(report.failure or report.e0 == 4 or (report.e0 >= 2 and report.e0 + report.e1 >= 6))
            action_bad = False
            if actions_valid and actions[block] != "NONVOICE":
                counts["action_known"] += 1
                action_bad = actions[block] in ACTION_BAD
                counts["action_bad"] += action_bad
                counts["forced_mute"] += actions[block] == "FORCED_MUTE"
                bad_run = bad_run + 1 if action_bad else 0
                max_bad = max(max_bad, bad_run)
            else:
                bad_run = 0
            emit("fec_bad" if bad else "suppressed" if action_bad else "received")
    nvoice, naction = counts["voice_blocks"], counts["action_known"]
    result.update(runs=runs, counts=dict(counts), duration_ms=position * 20,
                  fec_pct=100 * counts["fec_bad"] / nvoice if nvoice else None,
                  action_pct=100 * counts["action_bad"] / naction if nvoice and naction == nvoice else None,
                  max_action_ms=max_bad * 20 if nvoice and naction == nvoice else None)
    return result
