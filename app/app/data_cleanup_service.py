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
"""データ整理の設定・集計・表示の文言（画面なし）。

Qt のデータ整理の窓（app/data_cleanup_window.py）とネイティブ版の管理サービス（core/ui/controller.py）が
同じ設定キー・同じ自動削除の計画・同じ文言を使う。削除そのものは core.audio.data_cleanup.clean。
"""
from core.audio import data_cleanup as dc

AUTO_INTERVAL_SEC = 3600
AUTO_FIRST_DELAY_SEC = 60
CAP_KINDS = ("recordings", "dqpsk", "monitor", "iq")
KIND_SHORT = {"recordings": "録音", "wav": "WAV", "dqpsk": "DQPSK", "monitor": "利用監視ログ", "iq": "IQ・測定"}


def _bool(value, default):
    if value is None:
        return default
    return value if isinstance(value, bool) else str(value).lower() in ("true", "1")


def _number(value, default, kind):
    try:
        return kind(float(value)) if kind is int else kind(value)
    except (TypeError, ValueError):
        return default


def policy_from(get):
    """``get(name, default)`` (QSettings.value or the controller's registry preferences) →
    (自動削除が有効か, CleanupPolicy)."""
    keep = {kind: _number(get(f"cleanup/keep_days/{kind}", 0), 0, int) for kind in dc.KINDS}
    cap_gb = _number(get("cleanup/cap_gb", 0.0), 0.0, float)
    cap_kinds = tuple(kind for kind in CAP_KINDS if _bool(get(f"cleanup/cap/{kind}", kind != "monitor"), kind != "monitor"))
    policy = dc.CleanupPolicy(keep_days=keep, cap_bytes=int(cap_gb * (1 << 30)), cap_kinds=cap_kinds)
    return _bool(get("cleanup/auto", False), False), policy


def summary_text(result):
    text = f"{result.get('files', 0):,} ファイル（{dc.format_bytes(result['bytes'])}）をごみ箱へ移しました"
    if result["skipped"]:
        text += f"／書き込み中の {result['skipped']} 件は残しました"
    if result["errors"]:
        text += f"／{len(result['errors'])} 件は移せませんでした"
    return text


def plan_lines(inventory, selection):
    """The confirmation lines: per kind, the days and their size."""
    lines = []
    for kind in dc.KINDS:
        days = sorted(day for k, day in selection if k == kind)
        if days:
            size = sum(inventory.usage(kind, d).bytes for d in days)
            span = days[0] if len(days) == 1 else f"{days[0]} ～ {days[-1]}（{len(days)}日）"
            lines.append(f"・{dc.KIND_LABELS[kind]}: {span}  {dc.format_bytes(size)}")
    return lines


def plan_preview(inventory, policy, plan):
    """The 自動削除 box's line for the current settings."""
    if not policy.active():
        return "保存日数・容量の上限が未設定です"
    if not plan:
        return "今の設定で削除されるものはありません"
    size = sum(inventory.usage(kind, day).bytes for kind, day in set(plan)
               if not (kind == "wav" and ("recordings", day) in plan))
    return f"今の設定で削除される分: {len({d for _, d in plan})} 日分 {dc.format_bytes(size)}"


def total_text(inventory):
    days = inventory.days()
    sizes = {kind: sum(inventory.usage(kind, d).bytes for d in days) for kind in CAP_KINDS}
    return (f"合計 {dc.format_bytes(sum(sizes.values()))}（録音 {dc.format_bytes(sizes['recordings'])}・"
            f"DQPSK {dc.format_bytes(sizes['dqpsk'])}・利用監視ログ {dc.format_bytes(sizes['monitor'])}・"
            f"IQ・測定 {dc.format_bytes(sizes['iq'])}）")


def failure_detail(result):
    """The first ten files that could not be moved, for the warning after a partial clean."""
    detail = "\n".join(f"{p}: {e}" if p else str(e) for p, e in result["errors"][:10])
    more = f"\n…ほか {len(result['errors']) - 10} 件" if len(result["errors"]) > 10 else ""
    return detail + more
