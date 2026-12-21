# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""データ整理: 日付×種類の集計、ごみ箱へ移す対象、書き込み中の保護、自動削除の計画。"""
import os
import time

import pytest

from core.audio import data_cleanup as dc

from tests_support_cleanup import OLD, make_data, touch  # noqa: F401  (touch is imported from here by other tests)


@pytest.fixture
def data(tmp_path):
    return make_data(tmp_path)


def layout(data):
    return dc.DataLayout(data.root)


def test_inventory_counts_calls_and_bytes_per_day_and_kind(data):
    data("2026-10-09", 1)
    data("2026-10-09", 2, wav=False)
    data("2026-10-10", 1)
    data.dqpsk("2026-10-10", 1)
    data.log("2026-10-10")
    touch(data.root / "monitor" / "radio_stats.json")           # never a cleanup target
    touch(data.root / "manual_keys.csv")
    inv = dc.Inventory(layout(data))
    assert inv.days() == ["2026-10-10", "2026-10-09"]
    assert (inv.usage("recordings", "2026-10-09").count, inv.usage("recordings", "2026-10-09").bytes) == (2, 500)
    assert (inv.usage("wav", "2026-10-09").count, inv.usage("wav", "2026-10-09").bytes) == (1, 100)
    assert (inv.usage("dqpsk", "2026-10-10").count, inv.usage("dqpsk", "2026-10-10").bytes) == (1, 1010)
    assert inv.usage("monitor", "2026-10-10").bytes == 50 and inv.usage("monitor", "2026-10-09").count == 0
    assert inv.total_bytes() == 500 + 300 + 1010 + 50


def test_old_flat_files_are_dated_from_their_name(data):
    touch(data.root / "raw" / "20261001_000000_000000_ch01_351200000_aaaaaaaaaaaa.t98raw", 30)
    inv = dc.Inventory(layout(data))
    assert inv.usage("recordings", "2026-10-01").count == 1


def test_whole_days_go_to_the_bin_as_folders(data, recycle_bin):
    data("2026-10-09", 1)
    keep = data("2026-10-10", 1)
    folder = data.dqpsk("2026-10-09", 1)
    log = data.log("2026-10-09")
    result = dc.clean(layout(data), [("recordings", "2026-10-09"), ("dqpsk", "2026-10-09"), ("monitor", "2026-10-09")])
    assert sorted(recycle_bin.moved) == sorted([str(data.root / name / "2026-10-09") for name in ("raw", "edu", "rec")]
                                               + [folder, log])
    assert result["errors"] == [] and result["skipped"] == 0 and result["bytes"] == 300 + 1010 + 50
    assert result["files"] == 3 + 2 + 1
    assert all(os.path.exists(p) for p in keep)
    assert (data.root / "monitor").is_dir()


def test_wav_only_keeps_raw_and_edu(data, recycle_bin):
    files = data("2026-10-09", 1)
    dc.clean(layout(data), [("wav", "2026-10-09")])
    assert [os.path.exists(p) for p in files] == [True, True, False]


def test_files_being_written_are_left_alone(data, recycle_bin):
    old = data("2026-10-11", 1)
    live = data("2026-10-11", 2, mtime=time.time())
    live_session = data.dqpsk("2026-10-11", 1, mtime=time.time())
    result = dc.clean(layout(data), [("recordings", "2026-10-11"), ("dqpsk", "2026-10-11")])
    assert not any(os.path.exists(p) for p in old)
    assert all(os.path.exists(p) for p in live) and os.path.isdir(live_session)
    assert result["skipped"] == 4 and result["bytes"] == 300


def test_files_that_cannot_be_moved_are_reported(data, recycle_bin):
    data("2026-10-09", 1)
    folder = data.dqpsk("2026-10-09", 1)
    recycle_bin.locked.add(folder)
    result = dc.clean(layout(data), [("recordings", "2026-10-09"), ("dqpsk", "2026-10-09")])
    assert [p for p, _ in result["errors"]] == [folder] and result["bytes"] == 300


def policy(cap=0, cap_kinds=("recordings", "dqpsk"), **keep):
    days = {kind: 0 for kind in dc.KINDS}
    days.update(keep)
    return dc.CleanupPolicy(keep_days=days, cap_bytes=cap, cap_kinds=cap_kinds)


def test_auto_plan_keeps_the_last_n_days_including_today(data):
    for day in ("2026-10-08", "2026-10-09", "2026-10-10", "2026-10-11"):
        data(day, 1)
        data.log(day)
    inv = dc.Inventory(layout(data))
    plan = dc.plan_auto(inv, policy(recordings=2, wav=1, monitor=0), today="2026-10-11")
    assert sorted(plan) == [("recordings", "2026-10-08"), ("recordings", "2026-10-09"),
                            ("wav", "2026-10-08"), ("wav", "2026-10-09"), ("wav", "2026-10-10")]
    assert dc.plan_auto(inv, policy(), today="2026-10-11") == []


def test_auto_plan_drops_oldest_days_until_under_the_cap_but_never_today(data):
    for day in ("2026-10-08", "2026-10-09", "2026-10-10", "2026-10-11"):
        data(day, 1)                                   # 300 B a day
    data.dqpsk("2026-10-09", 1)                        # 1010 B
    data.log("2026-10-08")                             # not in the cap kinds
    inv = dc.Inventory(layout(data))
    plan = dc.plan_auto(inv, policy(cap=1000), today="2026-10-11")
    assert plan == [("recordings", "2026-10-08"), ("recordings", "2026-10-09"), ("dqpsk", "2026-10-09")]
    # Even a tiny cap leaves today's data.
    plan = dc.plan_auto(inv, policy(cap=1), today="2026-10-11")
    assert ("recordings", "2026-10-11") not in plan and ("recordings", "2026-10-10") in plan


def test_cap_counts_what_the_age_rule_already_removes(data):
    data("2026-10-09", 1)
    data("2026-10-10", 1)
    data.dqpsk("2026-10-10", 1)
    inv = dc.Inventory(layout(data))
    # WAV older than today goes by age (200 B left of 10-09/10-10 recordings + 1010 dqpsk = 1410).
    plan = dc.plan_auto(inv, policy(cap=1500, wav=1), today="2026-10-11")
    assert sorted(plan) == [("wav", "2026-10-09"), ("wav", "2026-10-10")]


def test_format_bytes():
    assert [dc.format_bytes(n) for n in (5, 2048, 5 << 20, 3 << 30)] == ["5 B", "2.0 KB", "5.0 MB", "3.0 GB"]
