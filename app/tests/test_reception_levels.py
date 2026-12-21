# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""録音一覧の受信レベル列: 利用監視の通話記録から録音ごとのレベルを引く。"""
import os
import time

import pytest

from core.analysis.reception_levels import ReceptionLevels, recording_key

HEADER = ("開始,秒,ch,MHz,CSM,別名,UC,秘話,秘話番号,判定,理由,種別,受信レベル(dB),CRC(%),受信80ms数,"
          "内部欠落80ms数,欠落未記録数,音声20ms数,FEC信頼不可20ms数,割当不明20ms数,FEC未確認20ms数,最長内部欠落ms")


def _log(tmp_path, rows):
    monitor = tmp_path / "monitor"
    monitor.mkdir(exist_ok=True)
    lines = [HEADER] + [f"{start},{sec},3R CH27,{mhz},,,0,OFF,,CSM不明,,音声,{level},100,,,,,,,,"
                        for start, sec, mhz, level in rows]
    (monitor / "usage_2026-10-23.csv").write_text("\ufeff" + "\n".join(lines) + "\n", encoding="utf-8")


def _raw(name):
    return os.path.join("raw", "2026-10-23", name)


def test_recording_key_reads_start_and_frequency():
    started, hz = recording_key(_raw("20261023_222806_955000_ch54_351362500_abc.t98raw"))
    assert hz == 351362500
    assert started == time.mktime(time.strptime("2026-10-23 22:28:06", "%Y-%m-%d %H:%M:%S")) + 0.955


def test_each_recording_gets_the_level_of_its_call(tmp_path):
    _log(tmp_path, [("2026-10-23 22:28:05", 7.3, "351.36250", 5.2),
                    ("2026-10-23 22:28:05", 3.0, "351.25000", 40.1),      # same time, other frequency
                    ("2026-10-23 22:28:21", 1.8, "351.36250", 9.8),
                    ("2026-10-23 22:29:00", 2.0, "351.36250", "")])       # no level measured
    levels = ReceptionLevels(str(tmp_path))
    assert levels.level_db(_raw("20261023_222806_955000_ch54_351362500_a.t98raw")) == 5.2
    assert levels.level_db(_raw("20261023_222806_100000_ch36_351250000_b.t98raw")) == 40.1
    assert levels.level_db(_raw("20261023_222822_000000_ch54_351362500_c.t98raw")) == 9.8
    assert levels.level_db(_raw("20261023_222901_000000_ch54_351362500_d.t98raw")) is None
    assert levels.level_db(_raw("20261023_223500_000000_ch54_351362500_e.t98raw")) is None   # no call
    assert levels.level_db("not_a_recording.t98raw") is None


def test_a_grown_log_is_read_again(tmp_path):
    _log(tmp_path, [("2026-10-23 22:28:05", 7.3, "351.36250", 5.2)])
    levels = ReceptionLevels(str(tmp_path))
    path = _raw("20261023_223010_000000_ch54_351362500_f.t98raw")
    assert levels.level_db(path) is None
    _log(tmp_path, [("2026-10-23 22:28:05", 7.3, "351.36250", 5.2), ("2026-10-23 22:30:09", 4.0, "351.36250", 12.5)])
    levels.refresh()
    assert levels.level_db(path) == 12.5


def test_the_log_is_checked_once_per_interval_not_once_per_recording(tmp_path, monkeypatch):
    import core.analysis.reception_levels as module
    _log(tmp_path, [("2026-10-23 22:28:05", 7.3, "351.36250", 5.2)])
    levels = ReceptionLevels(str(tmp_path))
    stats = []
    real_stat = module.os.stat
    monkeypatch.setattr(module.os, "stat", lambda p, *a, **k: stats.append(p) or real_stat(p, *a, **k))
    clock = {"now": 100.0}
    monkeypatch.setattr(module.time, "monotonic", lambda: clock["now"])
    path = _raw("20261023_222806_955000_ch54_351362500_a.t98raw")
    for _ in range(500):
        assert levels.level_db(path) == 5.2
    assert len(stats) == 1                                   # not 500
    clock["now"] += module.STAT_INTERVAL_SEC + 0.1           # a later list update checks again
    levels.level_db(path)
    assert len(stats) == 2
    levels.refresh()
    levels.level_db(path)
    assert len(stats) == 3


def test_a_log_that_disappears_gives_no_level(tmp_path):
    _log(tmp_path, [("2026-10-23 22:28:05", 7.3, "351.36250", 5.2)])
    levels = ReceptionLevels(str(tmp_path))
    path = _raw("20261023_222806_955000_ch54_351362500_a.t98raw")
    assert levels.level_db(path) == 5.2
    (tmp_path / "monitor" / "usage_2026-10-23.csv").unlink()
    levels.refresh()
    assert levels.level_db(path) is None


def test_the_clock_parser_agrees_with_strptime_and_mktime():
    import random
    from core.analysis.reception_levels import _parse_clock
    rng = random.Random(1)
    days = {}
    stamps = ["2026-10-23 00:00:00", "2026-10-23 23:59:59", "2024-02-29 12:00:00", "2026-12-31 23:59:59",
              "2026-01-01 00:00:00"]
    stamps += [f"20{rng.randint(20, 30)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d} "
               f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}" for _ in range(3000)]
    for text in stamps:
        assert _parse_clock(text, days) == time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S")), text


@pytest.mark.parametrize("text", ["", "2026-10-23", "2026/10/23 22:28:05", "2026-10-23 25:00:00",
                                  "2026-10-23 22:61:05", "2026-10-23T22:28:05", "abcdefghij klmnopqr"])
def test_a_malformed_clock_is_rejected_like_strptime(text):
    from core.analysis.reception_levels import _parse_clock
    with pytest.raises(ValueError):
        _parse_clock(text, {})
