# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツールの「統計」: 録音(raw・edu)から交信を集計する。

この受信機は SDR#版の rx_log.csv を書かないため、以前は統計が常に
「rx_log.csv が見つかりません」で止まっていた(2026-10-11)。
"""
import json
import struct
import time

import pytest

k = pytest.importorskip("key_tool")


@pytest.fixture
def data(tmp_path, monkeypatch):
    for name in ("raw", "edu"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(k, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(k, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(k, "RX_LOG_CSV", str(tmp_path / "rx_log.csv"))
    monkeypatch.setattr(k, "STATS_CACHE_JSON", str(tmp_path / "stats_cache.json"))
    monkeypatch.setattr(k, "load_manual_keys_full", lambda: ({"200000001": 1234}, {}, {}))
    monkeypatch.setattr(k, "load_user_alias", lambda: {})
    return tmp_path


def recording(root, stamp, freq, csm="", secret=0, frames=25, edu_frames=(), name="0e56e60df58b"):
    """A raw recording like CallRecording writes, plus its edu (``edu_frames``: [(crc_ok, uc)])."""
    day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
    base = f"{stamp}_000000_ch28_{freq}_{name}"
    (root / "raw" / day).mkdir(exist_ok=True)
    header = struct.pack("<8sqqII16sB3x", b"T98RAW03", freq, 0, 4, 9, csm.encode(), secret)
    (root / "raw" / day / f"{base}.t98raw").write_bytes(header + bytes(36 * frames))
    if edu_frames:
        (root / "edu" / day).mkdir(exist_ok=True)
        lines = [json.dumps({"type": "frame", "F": 1, "seq": i, "missed": 0,
                             "sacch": {"crcOK": ok, "userCode": uc, "makerCode": 0, "callStat": 0}})
                 for i, (ok, uc) in enumerate(edu_frames)]
        (root / "edu" / day / f"{base}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base


def epoch(stamp):
    return int(time.mktime(time.strptime(stamp, "%Y%m%d_%H%M%S")))


def test_sessions_and_crc_come_from_the_recordings(data):
    recording(data, "20261010_090000", 351_200_000, "200000001", secret=2, frames=125,
              edu_frames=[(True, 7)] * 8 + [(False, 0)] * 2)               # secret, key known
    recording(data, "20261010_091000", 351_206_250, "200000002", secret=2, edu_frames=[(True, 9)])
    recording(data, "20261010_092000", 467_000_000, "", secret=1)        # plain, no edu
    recording(data, "20261010_093000", 351_212_500, "", secret=0)        # unknown
    stats = k.compute_stats()
    sessions = {s[0]: s for s in stats["sessions"]}
    first = sessions[epoch("20261010_090000")]
    assert first == [epoch("20261010_090000"), 10.0, 351_200_000, "200000001", "KeyApplied", 7]
    assert sessions[epoch("20261010_091000")][4:] == ["SuspectedOn", 9]   # secret, no key yet
    assert sessions[epoch("20261010_092000")][4:] == ["Off", -1]
    assert sessions[epoch("20261010_093000")][4] == "Unknown"
    # The edu files have no header line: the frequency comes from the recording.
    assert sorted(stats["edu"]) == [[epoch("20261010_090000"), 351_200_000, 10, 8],
                                    [epoch("20261010_091000"), 351_206_250, 1, 1]]
    assert stats["meta"]["n_sessions"] == 4 and stats["meta"]["n_edu"] == 2
    assert [s[0] for s in stats["sessions"]] == sorted(s[0] for s in stats["sessions"])


def test_the_cache_skips_unchanged_recordings_and_rereads_grown_ones(data, monkeypatch):
    base = recording(data, "20261010_090000", 351_200_000, "200000002", secret=2, edu_frames=[(True, 7)])
    recording(data, "20261010_091000", 351_206_250, "200000003", secret=1)
    k.compute_stats()
    reads = []
    real = k.read_header_info
    monkeypatch.setattr(k, "read_header_info", lambda path: reads.append(path) or real(path))
    stats = k.compute_stats()
    assert reads == [] and stats["meta"]["n_sessions"] == 2                # all from the cache
    raw = next((data / "raw").rglob(f"{base}.t98raw"))
    raw.write_bytes(raw.read_bytes() + bytes(36 * 50))                     # still being recorded
    stats = k.compute_stats()
    assert len(reads) == 1 and max(s[1] for s in stats["sessions"]) > 4


def test_an_old_rx_log_is_used_for_its_period_and_recordings_after_it(data):
    (data / "rx_log.csv").write_text(
        "start,duration_s,freq_hz,csm,secret_state,user_code\n"
        "2026-10-09 10:00:00,3.5,351200000,200000009,Off,12\n", encoding="utf-8")
    recording(data, "20261009_090000", 351_200_000, "200000009", secret=1)   # also in the log's period
    recording(data, "20261010_090000", 351_206_250, "200000002", secret=1)
    stats = k.compute_stats()
    assert [(s[0], s[3]) for s in stats["sessions"]] == [(epoch("20261009_100000"), "200000009"),
                                                          (epoch("20261010_090000"), "200000002")]


def test_no_recordings_and_no_log_says_so(data):
    with pytest.raises(ValueError, match="集計できる交信がありません"):
        k.compute_stats()


def test_the_dashboard_renders_the_recording_stats(data, tmp_path, monkeypatch):
    recording(data, "20261010_090000", 351_200_000, "200000001", secret=2, edu_frames=[(True, 7)])
    out = k.render_dashboard(k.compute_stats(), "chart.umd.min.js", str(tmp_path / "dash.html"))
    html = open(out, encoding="utf-8").read()
    assert "__STATS_JSON__" not in html and '"n_sessions": 1' in html and "351200000" in html
