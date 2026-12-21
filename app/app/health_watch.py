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
"""受信の異常を見張り、通知する内容を決める(画面は持たない)。

見るもの:
  stall  RF受信処理から状態が届かない(SDRが外れた・IQが来ない)。戻ったら知らせる。
  freq   周波数ずれ(補正後の残り)が freq_hz 以上のまま FREQ_HOLD_SEC 続いた。
  quiet  どの ch でも交信が quiet_minutes 分ない(アンテナ外れなどの疑い)。
プロセスの終了は main_window が別に通知する。
"""
from dataclasses import dataclass

FREQ_HOLD_SEC = 120.0       # 自動補正が追いつく時間を見てから知らせる
FREQ_CLEAR_RATIO = 0.7      # しきい値の7割を下回ったら解除(行ったり来たりで何度も通知しない)
FREQ_MIN_CHANNELS = 2       # 1局だけだと送信機自体のずれが混じる


@dataclass(frozen=True)
class HealthSettings:
    stall: bool = True
    freq_hz: int = 300       # 0 = 見ない。同期が取れるのは約 ±333 Hz まで
    quiet_minutes: int = 0   # 0 = 見ない


@dataclass(frozen=True)
class HealthAlert:
    key: str
    title: str
    body: str


class HealthWatcher:
    def __init__(self):
        self.reset(0.0)

    def reset(self, now):
        """受信開始・帯域の切り替えで呼ぶ。"""
        self.stalled = False
        self.freq_since = None
        self.freq_alerted = False
        self.last_active = now
        self.quiet_alerted = False

    def update(self, now, settings, *, backend_state=None, freq_error=None, active=False):
        alerts = []
        stalled = backend_state == "STALLED"
        if settings.stall and stalled and not self.stalled:
            alerts.append(HealthAlert("stall", "RF受信が止まっています",
                                      "SDRからのデータが届いていません。USB接続を確かめ、"
                                      "戻らなければ受信を停止して開始し直してください。"))
        elif settings.stall and self.stalled and not stalled:
            alerts.append(HealthAlert("stall_recovered", "RF受信が再開しました", "SDRからのデータが再び届いています。"))
        self.stalled = stalled

        residual = _residual(freq_error)
        if settings.freq_hz > 0 and residual is not None and abs(residual) >= settings.freq_hz:
            if self.freq_since is None:
                self.freq_since = now
            if not self.freq_alerted and now - self.freq_since >= FREQ_HOLD_SEC:
                self.freq_alerted = True
                alerts.append(HealthAlert(
                    "freq", "周波数のずれが大きくなっています",
                    f"受信中の局から見て {residual:+.0f} Hz ずれています（{int(freq_error['channels'])}局）。"
                    "設定パネルの「周波数補正」で補正値を見直すか、自動補正をオンにしてください。"))
        elif residual is None or abs(residual) < settings.freq_hz * FREQ_CLEAR_RATIO or settings.freq_hz <= 0:
            self.freq_since = None
            self.freq_alerted = False

        if active:
            self.last_active = now
            self.quiet_alerted = False
        elif (settings.quiet_minutes > 0 and not self.quiet_alerted and not stalled
              and now - self.last_active >= settings.quiet_minutes * 60):
            self.quiet_alerted = True
            alerts.append(HealthAlert(
                "quiet", "交信が途絶えています",
                f"{settings.quiet_minutes} 分間、どの ch でも受信がありません。"
                "アンテナ・ケーブル・スケルチの設定を確かめてください。"))
        return alerts


def _residual(state):
    if not isinstance(state, dict):
        return None
    try:
        if int(state.get("channels", 0)) < FREQ_MIN_CHANNELS:
            return None
        return float(state["estimate_hz"])
    except (KeyError, TypeError, ValueError):
        return None
