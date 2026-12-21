# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.rf.channel_plan import (
    FULL_351_CENTER_HZ,
    FULL_351_CHANNELS,
    FULL_351_CHANNEL_COUNT,
    FULL_351_FIRST_HZ,
    FULL_351_SPACING_HZ,
    BANDS_BY_KEY,
    PLAN_BY_FREQUENCY,
    band_for_raster,
    channel_labels,
    uses_full_351_plan,
)


def test_all_97_frequencies_and_published_labels():
    assert len(FULL_351_CHANNELS) == FULL_351_CHANNEL_COUNT
    assert [c.slot_id for c in FULL_351_CHANNELS] == list(range(1, 98))
    assert [c.frequency_hz for c in FULL_351_CHANNELS] == [
        FULL_351_FIRST_HZ + index * FULL_351_SPACING_HZ for index in range(97)
    ]
    assert FULL_351_CHANNELS[0].label == "3T CH71"
    assert FULL_351_CHANNELS[11].label == "3T CH82"
    assert FULL_351_CHANNELS[12].label == "3U CH06"
    assert FULL_351_CHANNELS[21].label == "3U CH15"
    assert FULL_351_CHANNELS[22].label == "3S CH01"
    assert FULL_351_CHANNELS[26].label == "3S CH05"
    assert FULL_351_CHANNELS[27].label == "3R CH01"
    assert FULL_351_CHANNELS[56].label == "3R CH30"
    assert FULL_351_CHANNELS[57].label == "3T CH31"
    assert FULL_351_CHANNELS[96].label == "3T CH70"
    assert FULL_351_CHANNELS[48].frequency_hz == FULL_351_CENTER_HZ
    assert FULL_351_CHANNELS[-1].frequency_hz == 351_631_250


def test_plan_recognition_needs_full_geometry():
    assert uses_full_351_plan(FULL_351_CENTER_HZ, 6250, 97)
    assert not uses_full_351_plan(FULL_351_CENTER_HZ, 6250, 30)
    assert not uses_full_351_plan(351_293_750, 6250, 97)


def test_published_notes_match_reference_table():
    # airband-japan デジタル簡易無線 page: 3R CH15 351.28750 MHz is the calling channel.
    notes = {c.label: c.note for c in FULL_351_CHANNELS if c.note}
    assert notes == {"3R CH15": "呼出"}
    calling = next(c for c in FULL_351_CHANNELS if c.label == "3R CH15")
    assert calling.frequency_hz == 351_287_500 and calling.display == "3R CH15（呼出）"


def test_full_plan_matches_published_band_plan():
    def block(group, first, last, start_hz):
        return [(group, n, start_hz + (n - first) * 6250) for n in range(first, last + 1)]
    reference = (block("3R", 1, 30, 351_200_000) + block("3S", 1, 5, 351_168_750) +
                 block("3T", 31, 70, 351_387_500) + block("3T", 71, 82, 351_031_250) +
                 block("3U", 6, 15, 351_106_250))
    assert sorted(reference, key=lambda row: row[2]) == [
        (c.group, c.channel_number, c.frequency_hz) for c in FULL_351_CHANNELS]


def test_block_usage_and_era_follow_band_plan_table():
    # ブロック / 範囲 / 波数 / 用途 / 時期 (registered-station 351 MHz band plan)
    table = [("3R", 351_200_000, 351_381_250, 30, "地上用", "従来"),
             ("3S", 351_168_750, 351_193_750, 5, "上空用", "従来"),
             ("3T", 351_031_250, 351_100_000, 12, "地上用", "増波"),
             ("3T", 351_387_500, 351_631_250, 40, "地上用", "増波"),
             ("3U", 351_106_250, 351_162_500, 10, "上空用", "増波")]
    for group, low, high, count, usage, era in table:
        block = [c for c in FULL_351_CHANNELS if low <= c.frequency_hz <= high]
        assert len(block) == count
        assert {(c.group, c.usage, c.era) for c in block} == {(group, usage, era)}
    assert sum(row[3] for row in table) == FULL_351_CHANNEL_COUNT
    assert FULL_351_CHANNELS[12].block == "上空用・増波"


def test_licensed_bands_cover_the_allocations():
    # (key, first, last, count): 467 MHz 65 waves; 2023 repeater pairs 465/468
    # (10 each); 154 MHz 19 voice + 9 data waves, contiguous on 6.25 kHz.
    table = [("351", 351_031_250, 351_631_250, 97),
             ("467", 467_000_000, 467_400_000, 65),
             ("465", 465_096_875, 465_153_125, 10),
             ("468", 468_796_875, 468_853_125, 10),
             ("154", 154_443_750, 154_612_500, 28),
             ("taxi450", 450_868_750, 451_500_000, 102),
             ("taxi453", 453_243_750, 454_025_000, 126),
             ("taxi458", 458_868_750, 459_500_000, 102),
             ("taxi467", 467_743_750, 468_525_000, 126)]
    for key, first, last, count in table:
        band = BANDS_BY_KEY[key]
        assert band.modulation == ("auto" if key.startswith("taxi") else "4fsk")
        freqs = [c.frequency_hz for c in band.channels]
        assert (freqs[0], freqs[-1], band.count) == (first, last, count)
        assert all(b - a == FULL_351_SPACING_HZ for a, b in zip(freqs, freqs[1:]))
        assert [c.slot_id for c in band.channels] == list(range(1, count + 1))
        # The raster formula the backend uses reproduces every channel.
        assert freqs == [band.center_hz + (i - count // 2) * FULL_351_SPACING_HZ for i in range(count)]
        assert band_for_raster(band.center_hz, FULL_351_SPACING_HZ, count) is band
    assert BANDS_BY_KEY["351"].center_hz == FULL_351_CENTER_HZ
    data = [c.label for c in BANDS_BY_KEY["154"].channels if c.note == "データ"]
    assert data[0] == "154 CH20" and len(data) == 9
    assert BANDS_BY_KEY["154"].channels[19].frequency_hz == 154_562_500
    assert len(PLAN_BY_FREQUENCY) == sum(row[3] for row in table) + 18   # + the STD-T99 channels (two 9-ch groups)


def test_call_stat_is_unconfirmed_only_on_licensed_bands():
    from core.rf.channel_plan import call_stat_verified
    assert call_stat_verified(351_287_500)          # registered 3R CH15
    assert call_stat_verified(445_000_000)          # outside every plan
    assert call_stat_verified(None)
    for key in ("467", "465", "468", "154"):
        assert not any(call_stat_verified(c.frequency_hz) for c in BANDS_BY_KEY[key].channels)


def test_channel_labels_recognise_every_band():
    band = BANDS_BY_KEY["468"]
    labels = channel_labels({c.slot_id: c.frequency_hz for c in band.channels})
    assert labels[1] == "468中継 CH01"
    assert channel_labels({1: 467_000_000, 2: 467_006_250}) == {1: "CH01", 2: "CH02"}
