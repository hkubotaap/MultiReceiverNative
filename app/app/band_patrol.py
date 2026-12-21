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
"""帯域の自動巡回: 選んだ帯域を順に受信する。交信中はその帯域にとどまる(画面は持たない)。

切り替えは受信を止めない即時切り替え(main_window._switch_band_live)だけを使う。
再起動が要る帯域(サンプルレート・チャンネライザが違う)は巡回から外す。
"""
from dataclasses import dataclass

DEFAULT_DWELL_SEC = 30
DEFAULT_HANG_SEC = 5
DEFAULT_MAX_STAY_SEC = 300


@dataclass(frozen=True)
class PatrolSettings:
    bands: tuple = ()                    # 巡回する帯域キー(BANDS の順)
    dwell_sec: int = DEFAULT_DWELL_SEC    # 1帯域に最低いる時間
    hold: bool = True                     # 交信中はとどまる
    hang_sec: int = DEFAULT_HANG_SEC      # 交信が終わってから移るまで
    max_stay_sec: int = DEFAULT_MAX_STAY_SEC   # 交信が続いてもこれで移る(0=無制限)


def _setting(settings, key, default):
    """QSettings (value(key, default, type=)) or the native controller's registry Preferences (get)."""
    if hasattr(settings, "value"):
        return settings.value(key, default, type=type(default))
    value = settings.get(key, default)
    if isinstance(default, bool):
        return str(value).lower() in ("true", "1")
    try:
        return type(default)(value)
    except (TypeError, ValueError):
        return default


def load_patrol(settings):
    from core.rf.channel_plan import BANDS
    chosen = {key for key in str(_setting(settings, "patrol/bands", "")).split(",") if key}
    return PatrolSettings(
        bands=tuple(band.key for band in BANDS if band.key in chosen),
        dwell_sec=_setting(settings, "patrol/dwell_sec", DEFAULT_DWELL_SEC),
        hold=_setting(settings, "patrol/hold", True),
        hang_sec=_setting(settings, "patrol/hang_sec", DEFAULT_HANG_SEC),
        max_stay_sec=_setting(settings, "patrol/max_stay_sec", DEFAULT_MAX_STAY_SEC))


# The settings dialog's ranges (PatrolDialog / the native window).
DWELL_RANGE, HANG_RANGE, MAX_STAY_RANGE = (10, 3600), (1, 120), (0, 3600)
NOTE = ("受信を止めずに切り替えられる帯域だけを巡回します。"
        "SDRの設定が違って再起動が必要な帯域は、巡回中は飛ばします。"
        "録音は帯域が変わるところで区切ります。巡回は操作パネルの「巡回」でオン・オフします。")


def check_patrol(patrol):
    """Raise ValueError when ``patrol`` cannot be saved (fewer than two bands, values out of range)."""
    if len(patrol.bands) < 2:
        raise ValueError("巡回する帯域を2つ以上選んでください。")
    for value, (low, high) in ((patrol.dwell_sec, DWELL_RANGE), (patrol.hang_sec, HANG_RANGE),
                               (patrol.max_stay_sec, MAX_STAY_RANGE)):
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError("巡回の時間が範囲外です。")


def save_patrol(settings, patrol):
    """Store ``patrol`` in QSettings (setValue) or the native controller's Preferences (set)."""
    store = settings.setValue if hasattr(settings, "setValue") else settings.set
    store("patrol/bands", ",".join(patrol.bands))
    store("patrol/dwell_sec", int(patrol.dwell_sec))
    store("patrol/hold", bool(patrol.hold))
    store("patrol/hang_sec", int(patrol.hang_sec))
    store("patrol/max_stay_sec", int(patrol.max_stay_sec))


class BandPatrol:
    def __init__(self):
        self.arrived = 0.0
        self.last_active = None
        self.skipped = set()      # 即時に切り替えられなかった帯域(この受信の間は外す)

    def reset(self, now):
        self.arrived = now
        self.last_active = None

    def arrive(self, now):
        """帯域を切り替えたときに呼ぶ。"""
        self.reset(now)

    def due(self, now, settings, active):
        """今の帯域を離れる時刻なら True。active は今どれかの ch で交信中か。"""
        if active:
            self.last_active = now
        stay = now - self.arrived
        if stay < settings.dwell_sec:
            return False
        if settings.max_stay_sec and stay >= max(settings.max_stay_sec, settings.dwell_sec):
            return True
        if settings.hold and self.last_active is not None and now - self.last_active < settings.hang_sec:
            return False
        return True

    def next_band(self, current, settings):
        """current の次に巡回する帯域。巡回先が自分しかなければ None。"""
        bands = [band for band in settings.bands if band not in self.skipped]
        if not bands or bands == [current]:
            return None
        if current in bands:
            return bands[(bands.index(current) + 1) % len(bands)]
        return bands[0]
