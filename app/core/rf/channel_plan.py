# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""STD-T98 channel plans: the 97-channel 351 MHz plan and the other receive bands.

The SDR and IPC use a contiguous, one-based slot id.  The published channel
numbers are not contiguous in frequency order, and the airborne 3S/3U numbers
overlap the ground 3R numbers, so the group is part of the display label.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path


FULL_351_FIRST_HZ = 351_031_250
FULL_351_CENTER_HZ = 351_331_250
FULL_351_SPACING_HZ = 6_250
FULL_351_CHANNEL_COUNT = 97
FULL_351_PFB_CHANNELS = 128
MAX_BAND_CHANNELS = 126   # the widest band (453/467 MHz タクシー無線) in the 128-bin channelizer


@dataclass(frozen=True)
class ChannelInfo:
    slot_id: int
    group: str
    channel_number: int
    frequency_hz: int
    note: str = ""
    usage: str = ""   # 地上用 / 上空用
    era: str = ""     # 従来 / 増波

    @property
    def block(self) -> str:
        """Block description, e.g. "上空用・増波"."""
        return "・".join(part for part in (self.usage, self.era) if part)

    @property
    def label(self) -> str:
        return f"{self.group} CH{self.channel_number:02d}" if self.group not in ("", "CH") else f"CH{self.channel_number:02d}"

    @property
    def display(self) -> str:
        """Label plus the published note, e.g. "3R CH15（呼出）"."""
        return f"{self.label}（{self.note}）" if self.note else self.label


def full_351_channels() -> tuple[ChannelInfo, ...]:
    """Return 3T/3U/3S/3R/3T slots from 351.03125 to 351.63125 MHz."""
    # Blocks in frequency order: (group, first ch, last ch, usage, era).
    sections = (
        ("3T", 71, 82, "地上用", "増波"),   # 351.03125–351.10000 MHz, 12 ch
        ("3U", 6, 15, "上空用", "増波"),    # 351.10625–351.16250 MHz, 10 ch
        ("3S", 1, 5, "上空用", "従来"),     # 351.16875–351.19375 MHz,  5 ch
        ("3R", 1, 30, "地上用", "従来"),    # 351.20000–351.38125 MHz, 30 ch
        ("3T", 31, 70, "地上用", "増波"),   # 351.38750–351.63125 MHz, 40 ch
    )
    # Published notes per (group, channel): 3R CH15 is the calling channel.
    notes = {("3R", 15): "呼出"}
    channels = []
    for group, first, last, usage, era in sections:
        for number in range(first, last + 1):
            slot_id = len(channels) + 1
            channels.append(ChannelInfo(
                slot_id=slot_id,
                group=group,
                channel_number=number,
                frequency_hz=FULL_351_FIRST_HZ + (slot_id - 1) * FULL_351_SPACING_HZ,
                note=notes.get((group, number), ""),
                usage=usage,
                era=era,
            ))
    return tuple(channels)


FULL_351_CHANNELS = full_351_channels()


def uses_full_351_plan(center_freq: float, spacing: int, num_channels: int) -> bool:
    return (
        num_channels == FULL_351_CHANNEL_COUNT
        and spacing == FULL_351_SPACING_HZ
        and abs(center_freq - FULL_351_CENTER_HZ) < 1
    )


FULL_351_BY_FREQUENCY = {info.frequency_hz: info for info in FULL_351_CHANNELS}


# ---------------------------------------------------------------------------
# Receive bands. Every band below is STD-T98 digital simple radio on the same
# 6.25 kHz raster, so the decoder is identical; only the tuning changes. Each
# fits one channelizer span (FULL_351_PFB_CHANNELS bins = 800 kHz), so a band
# is a center frequency plus a channel count.
#
#   351 MHz  registered stations (登録局)   351.03125–351.63125 MHz, 97 ch
#   467 MHz  licensed stations (免許局)     467.00000–467.40000 MHz, 65 ch
#   465/468  licensed repeater pairs        465.096875–465.153125 /
#            (2023 増波, 二周波半複信)        468.796875–468.853125 MHz, 10 pairs;
#            either group may be the repeater's transmit side.
#   154 MHz  licensed stations (免許局)     154.44375–154.55625 MHz (19 ch voice)
#                                          154.56250–154.61250 MHz (9 ch data)
#
# The 467/465/468/154 channel numbers are slot order from the low edge, not a
# published numbering (radio makers number them differently).
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Band:
    key: str
    name: str
    channels: tuple[ChannelInfo, ...]
    # "4fsk": STD-T98/T102 4値FSK. "auto": 4値FSK (STD-T102) と π/4シフトQPSK (STD-T61)
    # が同じ帯域・同じ6.25 kHz間隔に混在するので、chごとに判別する (タクシー無線)。
    modulation: str = "4fsk"
    # The voice codec of the band's system (core.rf.reception_plan.CODECS). "auto" = AMBE+2 with
    # RALCWI told apart by its reversed sync polarity (STD-T98); a profile may override it per band.
    voice_codec: str = "auto"

    @property
    def count(self) -> int:
        return len(self.channels)

    @property
    def center_hz(self) -> int:
        """Center of the raster: slot n//2 sits on the DC bin (see build_channel_map)."""
        if self.key == "t99":
            return (self.channels[0].frequency_hz + self.channels[-1].frequency_hz) // 2
        return self.channels[self.count // 2].frequency_hz


def _uniform_channels(group, first_hz, count, usage, notes=None, first_number=1) -> tuple[ChannelInfo, ...]:
    notes = notes or {}
    return tuple(ChannelInfo(
        slot_id=index + 1,
        group=group,
        channel_number=first_number + index,
        frequency_hz=first_hz + index * FULL_351_SPACING_HZ,
        note=notes.get(first_number + index, ""),
        usage=usage,
    ) for index in range(count))


# タクシー無線 (SCPC, 6.25 kHz, AMBE+2): STD-T102 = 4値FSK、STD-T61 = π/4シフトQPSK。
# 同じ4帯域を共用する。出典: rxlife.net デジタル無線の規格等まとめ。
TAXI_RANGES = (
    ("450", 450_868_750, 451_500_000),
    ("453", 453_243_750, 454_025_000),
    ("458", 458_868_750, 459_500_000),
    ("467", 467_743_750, 468_525_000),
)
TAXI_USAGE = "タクシー無線"


def _taxi_band(label, first_hz, last_hz) -> Band:
    count = (last_hz - first_hz) // FULL_351_SPACING_HZ + 1
    return Band(f"taxi{label}", f"{label}MHz タクシー無線（{count}ch）",
                _uniform_channels(f"T{label}", first_hz, count, TAXI_USAGE), modulation="auto")


TAXI_BANDS = tuple(_taxi_band(*item) for item in TAXI_RANGES)

# デジタル小電力コミュニティ無線 (ARIB STD-T99): SCPC 4値FSK with the STD-T98 raster, frame, sync word
# and whitening; the voice is TOKUDER (core.audio.tokuder_live). 18 channels in two groups 4 MHz
# apart: a 1024-bin (6.4 MHz) channelizer extracts only the 18 occupied bins.
# CH18 is the calling channel. Source: STD-T99 4.1-E1 Annex 2 §3.2.
T99_USAGE = "コミュニティ無線"
T99_GROUPS = (("142", 142_934_375, 1), ("146", 146_934_375, 10))
T99_GROUP_CHANNELS = 9
T99_GROUP_BANDS = tuple(
    Band(f"t99_{label}", f"{label}MHz コミュニティ無線（9ch）",
         _uniform_channels("T99", first_hz, T99_GROUP_CHANNELS, T99_USAGE, {18: "呼出"}, first_number=first),
         voice_codec="tokuder")
    for label, first_hz, first in T99_GROUPS)
T99_CHANNELS = tuple(
    ChannelInfo(i + 1, c.group, c.channel_number, c.frequency_hz, c.note, c.usage, c.era)
    for i, c in enumerate(c for band in T99_GROUP_BANDS for c in band.channels))
T99_BANDS = T99_GROUP_BANDS + (Band("t99", "142/146MHz コミュニティ無線（18ch）", T99_CHANNELS, voice_codec="tokuder"),)
T99_FREQUENCIES = frozenset(c.frequency_hz for c in T99_CHANNELS)


def channel_frequency_offsets(center_hz, spacing, count):
    """Published channel offsets, including sparse bands; contiguous for other rasters."""
    band = band_for_raster(center_hz, spacing, count)
    if band:
        return [c.frequency_hz - center_hz for c in band.channels]
    return [(i - count // 2) * spacing for i in range(count)]


def is_t99_frequency(frequency_hz) -> bool:
    """Whether a channel frequency (Hz) is one of the 18 STD-T99 channels (TOKUDER voice)."""
    try:
        return round(float(frequency_hz)) in T99_FREQUENCIES
    except (TypeError, ValueError, OverflowError):
        return False


BUILTIN_BANDS = (
    Band("351", "351MHz 登録局（97ch）", FULL_351_CHANNELS),
    Band("467", "467MHz 免許局（65ch）", _uniform_channels("467", 467_000_000, 65, "免許局")),
    Band("468", "468MHz 免許局 中継用（10ch）", _uniform_channels("468中継", 468_796_875, 10, "免許局・中継用")),
    Band("465", "465MHz 免許局 中継用（10ch）", _uniform_channels("465中継", 465_096_875, 10, "免許局・中継用")),
    Band("154", "154MHz 免許局（28ch）", _uniform_channels(
        "154", 154_443_750, 28, "免許局", {number: "データ" for number in range(20, 29)})),
) + TAXI_BANDS + T99_BANDS + (
    # The user's existing u1..u4 survey raster, not an official published channel assignment.
    Band("mlit_k", "148–149.9MHz 国交省K-λ候補（305ch）",
         _uniform_channels("K", 148_000_000, 305, "ユーザー定義")),
)

# ---------------------------------------------------------------------------
# User bands (帯域の管理): STD-T98 on the same 6.25 kHz raster, a first
# frequency plus a channel count, kept in custom_bands.json next to
# audio_settings.json so every process (GUI, RF backend, audio service,
# 記録確認ツール) sees the same list. STD_T98_CUSTOM_BANDS overrides the path;
# set to "" it disables user bands (tests).
# ---------------------------------------------------------------------------
CUSTOM_USAGE = "ユーザー定義"
CUSTOM_KEY_PREFIX = "u"
MAX_CUSTOM_CHANNELS = FULL_351_CHANNEL_COUNT   # one PFB span; also what a live switch can reach


@dataclass(frozen=True)
class CustomBandSpec:
    key: str
    name: str
    first_hz: int
    count: int
    group: str = ""
    first_number: int = 1
    memo: str = ""

    def band(self) -> Band:
        return Band(self.key, self.name, _uniform_channels(
            self.group or "CH", self.first_hz, self.count, CUSTOM_USAGE, first_number=self.first_number))

    def to_dict(self):
        return {"key": self.key, "name": self.name, "first_hz": self.first_hz, "count": self.count,
                "group": self.group, "first_number": self.first_number, "memo": self.memo}

    def validate(self):
        """Raise ValueError (Japanese message) when the band cannot be received."""
        if not self.name.strip():
            raise ValueError("名前を入れてください。")
        if not str(self.key).startswith(CUSTOM_KEY_PREFIX):
            raise ValueError("ユーザー定義の帯域ではありません。")
        if not 1 <= self.count <= MAX_CUSTOM_CHANNELS:
            raise ValueError(f"ch 数は 1〜{MAX_CUSTOM_CHANNELS} にしてください（帯域幅 "
                             f"{MAX_CUSTOM_CHANNELS * FULL_351_SPACING_HZ / 1000:.2f} kHz まで）。")
        if not 24_000_000 <= self.first_hz <= 1_766_000_000:
            raise ValueError("周波数は 24〜1766 MHz の範囲にしてください。")
        if len(self.group) > 12:
            raise ValueError("ch 名の頭は 12 文字までにしてください。")
        if not 0 <= self.first_number <= 9999:
            raise ValueError("最初の ch 番号は 0〜9999 にしてください。")


def custom_bands_path():
    value = os.environ.get("STD_T98_CUSTOM_BANDS")
    if value is not None:
        return Path(value) if value else None
    return Path(__file__).resolve().parents[3] / "data" / "custom_bands.json"


def load_custom_specs(path=None) -> list:
    """User bands from the file; unreadable entries are skipped."""
    path = custom_bands_path() if path is None else path
    if path is None:
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    specs, seen = [], {band.key for band in BUILTIN_BANDS}
    for item in data.get("bands", []) if isinstance(data, dict) else []:
        try:
            spec = CustomBandSpec(str(item["key"]), str(item["name"]), int(item["first_hz"]), int(item["count"]),
                                  str(item.get("group", "")), int(item.get("first_number", 1)),
                                  str(item.get("memo", "")))
            spec.validate()
        except (KeyError, TypeError, ValueError):
            continue
        if spec.key not in seen:
            seen.add(spec.key)
            specs.append(spec)
    return specs


def save_custom_specs(specs, path=None):
    path = custom_bands_path() if path is None else path
    if path is None:
        raise OSError("ユーザー定義の帯域は保存できません（STD_T98_CUSTOM_BANDS が空）")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"bands": [spec.to_dict() for spec in specs]}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    os.replace(temporary, path)
    reload_bands(path)


def new_custom_key(specs) -> str:
    used = {spec.key for spec in specs}
    number = 1
    while f"{CUSTOM_KEY_PREFIX}{number}" in used:
        number += 1
    return f"{CUSTOM_KEY_PREFIX}{number}"


# Mutated in place by reload_bands(), so `from channel_plan import BANDS` stays current.
BANDS = []
BANDS_BY_KEY = {}
PLAN_BY_FREQUENCY = {}
CUSTOM_SPECS = []


def reload_bands(path=None):
    """Built-in bands followed by the user bands. A built-in channel keeps its label
    when a user band covers the same frequency."""
    specs = load_custom_specs(path)
    bands = list(BUILTIN_BANDS) + [spec.band() for spec in specs]
    BANDS[:] = bands
    CUSTOM_SPECS[:] = specs
    BANDS_BY_KEY.clear()
    BANDS_BY_KEY.update((band.key, band) for band in bands)
    PLAN_BY_FREQUENCY.clear()
    for band in bands:
        for info in band.channels:
            PLAN_BY_FREQUENCY.setdefault(info.frequency_hz, info)
    return bands


def is_custom_band(key) -> bool:
    return bool(key) and key in BANDS_BY_KEY and key not in {band.key for band in BUILTIN_BANDS}


reload_bands()

def band_modulation(band_key) -> str:
    band = BANDS_BY_KEY.get(band_key)
    return band.modulation if band else "4fsk"


def call_stat_verified(frequency_hz) -> bool:
    """Whether SACCH CallStat (plain/secret) is known to mean the same here.

    Its meaning was established on 351 MHz registered-station radios. On the
    licensed bands a call marked plain has been seen decoding to non-speech
    (467.1125 MHz, 2026-10-05), so there it is shown as unconfirmed.
    """
    info = PLAN_BY_FREQUENCY.get(round(frequency_hz)) if frequency_hz else None
    # User bands: nothing is known about their radios either.
    return not (info is not None and (info.usage.startswith("免許局")
                                      or info.usage in (CUSTOM_USAGE, TAXI_USAGE, T99_USAGE)))


def band_for_raster(center_freq: float, spacing: int, num_channels: int):
    """The band whose published raster this geometry is, or None."""
    if spacing != FULL_351_SPACING_HZ:
        return None
    return next((band for band in BANDS
                 if band.count == num_channels and abs(center_freq - band.center_hz) < 1), None)


def channel_labels(frequencies) -> dict[int, str]:
    """Display labels for a ``{slot_id: frequency_hz}`` raster, matching the channel cards.

    A known band's raster uses its group/channel labels; any other raster
    keeps the contiguous slot number.
    """
    slots = {int(slot): int(freq) for slot, freq in frequencies.items()}
    for band in BANDS:
        if len(slots) == band.count and all(
                slots.get(info.slot_id) == info.frequency_hz for info in band.channels):
            return {info.slot_id: info.display for info in band.channels}
    return {slot: f"CH{slot:02d}" for slot in slots}
