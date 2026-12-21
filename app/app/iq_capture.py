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
"""受信信号の記録（解析用）の文言・見積もり・状態表示（画面なし）。

Qt の MainWindow（アンテナ・ゲインタブの「記録する」）とネイティブ版の管理サービスが同じものを使う。
記録そのものは RF バックエンドの file_sink（StackSupervisor.capture_iq、制御メッセージ 14）。
"""
import time
from pathlib import Path

LABEL = "受信信号の記録（解析用）"
TIP = ("受信を続けたまま、SDRから受けた信号（全ch分）をそのままファイルに記録します。\n"
       "弱い局の復調の改善を、同じ信号で何度も試すために使います（約6.4 MB/秒・800 kS/sのとき）。\n"
       "交信の多い時間帯、特に弱い局が話しているときに記録してください。")
SECONDS_RANGE = (10, 600)
DEFAULT_SECONDS = 60
IDLE_TEXT = "受信中（ローカル受信）に記録できます"
STARTING_TEXT = "記録を始めています…"
NOT_READY = "ローカル受信で受信を開始してから記録してください。"
SEND_FAILED = "受信部に指示を送れませんでした（受信の開始直後は数秒待ってください）。"


def capture_rate(config):
    """Samples per second written (the channelizer input), or None without a local session."""
    if config is None:
        return None
    from core.rf.backend_config import derive_rates
    return derive_rates(config.sdr, config.channelizer).samp_rate_post_resamp1


def estimate_text(rate, seconds):
    if not rate:
        return IDLE_TEXT
    return f"約 {rate * 8 * seconds / 1e6:,.0f} MB（{rate / 1e3:.0f} kS/s）"


def new_path(data_dir, tag=None):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return Path(data_dir) / "iq_capture" / (f"{stamp}_{tag}.cf32" if tag else f"{stamp}.cf32")


def selection_tag(frequencies):
    """File name part naming the channels a recording was started for, e.g. ``sel_351.2125MHz``.

    The recording itself always holds every channel; the name records which ones were wanted."""
    hz = sorted(set(frequencies))
    if len(hz) <= 3:
        return "sel_" + "_".join(f"{f / 1e6:.4f}MHz" for f in hz)
    return f"sel_{len(hz)}ch_{hz[0] / 1e6:.4f}-{hz[-1] / 1e6:.4f}MHz"


def state_text(state):
    """(text, recording) of the backend's {"iq_capture": ...} status, or None before it reports."""
    if not state:
        return None
    name = Path(state.get("path", "")).name
    if state.get("state") == "recording":
        return f"記録中… {name}（{state.get('seconds', 0):.0f} 秒）", True
    if state.get("state") == "done":
        return (f"記録しました: {name}（{state.get('seconds', 0):.0f} 秒・{state.get('bytes', 0) / 1e6:,.0f} MB）", False)
    return None
