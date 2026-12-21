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
"""Process chip state shared by the Qt window and the native controller (no Qt)."""

PROCESS_LABELS = {"backend": "RF", "protocol": "プロトコル", "secret": "秘話解析", "audio": "音声"}
STATE_TEXT = {"starting": "起動中…", "warn": "要確認", "stalled": "応答なし", "exited": "停止"}
STARTING_DETAIL = "最初の報告待ち（SDRを開いている途中など）"


def process_tone(process_view):
    """Chip tone: running / starting / warn / stalled / exited.

    Service summaries are ``key=value`` metrics ("OK" from the UHD health
    check). Any free text -- a recording error, UHD drift -- needs attention.
    """
    if process_view.state == "EXITED":
        return "exited"
    if process_view.state == "STALLED":
        return "stalled"
    if process_view.state != "RUNNING":
        return "starting"
    detail = (process_view.detail or "").strip()
    if detail and detail != "OK" and any("=" not in token for token in detail.split()):
        return "warn"
    return "running"


def process_chip(process_view):
    """Plain-text chip for the native window; same wording as ProcessBadge."""
    tone = process_tone(process_view)
    detail = process_view.detail or ""
    if tone == "starting" and not detail:
        detail = STARTING_DETAIL
    return dict(name=process_view.name, label=PROCESS_LABELS.get(process_view.name, process_view.name),
                state=process_view.state, tone=tone, text=STATE_TEXT.get(tone, ""), detail=detail,
                pid=process_view.pid, script=process_view.script_name,
                silent=float(process_view.silent_seconds))
