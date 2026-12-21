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
"""π/4-DQPSK / RTCM3 受信・解析の表と保存済みセッションの読み込み（画面なし）。

Qt の DqpskAnalysis（app/dqpsk_controls.py）とネイティブ版の管理サービスが同じ列・文言・読み込みを使う。
"""
import json
from pathlib import Path

TITLE = 'π/4-DQPSK / RTCM3 受信・解析'
HEADERS = ('MHz', 'CSM', 'CRC合格', 'CRC不一致候補', 'PICH合格', 'CFO Hz', '集中度', '欠落samples')
LIVE_TEXT = 'ライブ受信：CRC合格データを表示'
EMPTY_TEXT = 'データ受信を有効にして受信を開始すると解析結果を表示します。'
MESSAGES_TIP = '保存済みデータの各RTCM3電文を選び、フィールド解析結果を表示します。'
WHOLE_SESSION = 'セッション全体の解析結果'
NOTE = ('1005の座標は基準局アンテナ基準点です。MSMのTOWには週番号がありません。\n'
        'CRC合格は測位品質を保証しません。CSM・GNSS受信機情報・無線機識別は別の情報です。')
TAIL_BYTES = 8 * 1024 * 1024
MAX_MESSAGES = 500


def row_values(state):
    """One table row of a receiver state (live or a session's metadata.json)."""
    return [f"{state['frequency_hz'] / 1e6:.6f}", state.get('csm') or '—', str(state.get('packets', 0)),
            str(state.get('crc_failures', 0)), str(state.get('pich_valid', 0)),
            f"{state.get('cfo_hz', 0):.1f}", f"{state.get('concentration', 0):.4f}", str(state.get('dropped_samples', 0))]


def details(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


def message_label(event):
    fields = event.get('fields', {})
    return f"RTCM {fields.get('message_type')} / TOW {fields.get('epoch_tow_ms', '—')} / sample {event.get('sample_offset')}"


def load_session(filename):
    """(state, packet events) of a saved session's metadata.json; ValueError / OSError when it cannot be read.

    Reads a bounded tail of a long-running session's analysis.jsonl and keeps the last MAX_MESSAGES
    complete packet records without blocking on the whole log."""
    path = Path(filename)
    state = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(state, dict) or not isinstance(state.get('frequency_hz'), (int, float)):
        raise ValueError('受信セッションのメタデータではありません。')
    rows = []
    events_path = path.parent / 'analysis.jsonl'
    if events_path.exists():
        with events_path.open('rb') as handle:
            start = max(0, events_path.stat().st_size - TAIL_BYTES)
            handle.seek(start)
            if start:
                handle.readline()
            for line in handle:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue  # a live session may end in a partial line
                if isinstance(event, dict) and event.get('event') == 'packet':
                    rows.append(event)
    return state, rows[-MAX_MESSAGES:]
