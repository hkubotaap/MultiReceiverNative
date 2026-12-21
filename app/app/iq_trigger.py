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
"""Start a 受信信号の記録 (IQ capture) when a call of interest begins.

Pure logic, fed from the GUI poll like CallNotifier: a call matching the user codes or
frequencies starts one capture of the channelizer input, so the signal around that call is
kept without sitting at the screen. The capture starts when the call is recognised (the
SACCH user code arrives about a second in), so the very first moments are not included.
"""
import re
from pathlib import Path

from app.call_notifier import CallNotifier, NotifyRules, parse_user_codes

KEEP_RANGE = (1, 200)
DEFAULT_KEEP = 20
DEFAULT_COOLDOWN_SEC = 60
TAG = "trig"


_CHANNEL = re.compile(r"ch\.?\s*0*(\d+)", re.IGNORECASE)


def parse_targets(text):
    """Split a free-text list into (channel slots, frequencies in Hz), both sorted.

    Channels are written ``CH3`` / ``CH03`` / ``ch 3``; frequencies in MHz (351.2125) or Hz
    (351212500). Anything else is ignored. A bare number is a frequency, never a channel.
    """
    text = str(text).replace("、", ",").replace("，", ",")
    slots = {int(match.group(1)) for match in _CHANNEL.finditer(text)}
    found = set()
    for token in _CHANNEL.sub(" ", text).replace(" ", ",").split(","):
        try:
            value = float(token.strip())
        except ValueError:
            continue
        hz = round(value if value >= 1e6 else value * 1e6)
        if hz > 0:
            found.add(hz)
    return sorted(slots), sorted(found)


def parse_frequencies(text, slot_frequency=None):
    """Frequencies (Hz, sorted) named by the list: its own frequencies plus the frequency of each
    listed channel according to ``slot_frequency`` (channels outside the band are dropped)."""
    slots, found = parse_targets(text)
    found = set(found)
    for slot in slots:
        hz = (slot_frequency or {}).get(slot)
        if hz:
            found.add(int(hz))
    return sorted(found)


def format_targets(text):
    """The list in one canonical spelling, e.g. ``CH03, 351.2625`` (stored and shown to the user)."""
    slots, found = parse_targets(text)
    return ", ".join([f"CH{slot:02d}" for slot in slots]
                     + [f"{hz / 1e6:.6f}".rstrip("0").rstrip(".") for hz in found])


def summary_text(user_codes, slots, frequencies_hz, labels=None):
    """One line naming what triggers a capture, e.g. ``UC 98, 137 / CH03, CH05 / 351.2625 MHz``.

    ``labels`` ({slot: display name}) names the channels as the history and cards do (e.g. ``3T CH71``)."""
    parts = []
    if user_codes:
        parts.append("UC " + ", ".join(str(code) for code in user_codes))
    if slots:
        parts.append(", ".join((labels or {}).get(slot) or f"CH{slot:02d}" for slot in slots))
    if frequencies_hz:
        parts.append(", ".join(f"{hz / 1e6:.4f}".rstrip("0").rstrip(".") for hz in frequencies_hz) + " MHz")
    return " / ".join(parts) if parts else "条件なし"


def warning_text(on, user_codes, slots, frequencies_hz):
    """Why a switched-on trigger will never record, or ``""``."""
    if on and not (user_codes or slots or frequencies_hz):
        return "条件が空です。ユーザコードかチャンネルを選ぶまで記録しません。"
    return ""


def file_tag(notice, frequency_hz):
    """File name part naming why this capture started, e.g. ``trig_uc98_351.2125MHz``."""
    parts = [TAG]
    if notice.user_code is not None:
        parts.append(f"uc{notice.user_code}")
    if frequency_hz:
        parts.append(f"{frequency_hz / 1e6:.4f}MHz")
    return "_".join(parts)


class IqTrigger:
    def __init__(self):
        self.notifier = CallNotifier()

    def update(self, channels, user_codes, frequencies, frequency_of, now, cooldown=DEFAULT_COOLDOWN_SEC):
        """The first call that started matching since the last poll, or None. Keep calling it
        while a capture runs so calls already in progress are not taken for new ones."""
        rules = NotifyRules(frequencies=frozenset(frequencies), user_codes=frozenset(user_codes))
        if not rules:
            self.notifier.calls.clear()
            return None
        notices = self.notifier.update(channels, rules, frequency_of, now, cooldown)
        return notices[0] if notices else None


def prune(folder, keep):
    """Delete the oldest triggered captures (and their .json) beyond ``keep``; returns the count."""
    folder = Path(folder)
    try:
        files = sorted(folder.glob(f"*_{TAG}_*.cf32"))
    except OSError:
        return 0
    removed = 0
    for path in files[:max(0, len(files) - keep)]:
        for target in (path, path.with_name(path.name + ".json")):
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                continue
        removed += 1
    return removed


__all__ = ["IqTrigger", "parse_frequencies", "parse_targets", "format_targets", "parse_user_codes", "file_tag", "prune", "summary_text", "warning_text",
           "KEEP_RANGE", "DEFAULT_KEEP", "DEFAULT_COOLDOWN_SEC"]
