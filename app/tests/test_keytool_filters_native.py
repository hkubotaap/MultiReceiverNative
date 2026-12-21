# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_filters.exe (keytool/filters.cpp) against key_tool.py: the filter helpers, KeyTool._file_field and KeyTool._passes_filters on temporary recording trees."""
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_filters.exe", NATIVE / "build" / "keytool_filters.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_filters.exe is not built")
sys.path.insert(0, str(APP))

key_tool = pytest.importorskip("key_tool")
from core.analysis.reception_levels import ReceptionLevels  # noqa: E402
from core.crypto.secret_key import format_secret_key  # noqa: E402
from core.rf.channel_plan import PLAN_BY_FREQUENCY  # noqa: E402


def native(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply["result"]


def test_the_pure_helpers_match_the_python():
    tods = ["22:00", "6:30", "0630", " 23:59 ", "24:00", "12:60", "ab", "", "1:2", "123", "12:", "9:05"]
    names = [f"20261212_{h:02d}{m:02d}00_000001_ch1_351362500_ab.t98raw" for h, m in [(0, 0), (6, 29), (6, 30), (12, 0), (22, 0), (23, 59)]] + ["short", "20261212_ab0000_x.t98raw"]
    pairs = [(a, b) for a in ("22:00", "06:00", "6:30", "bad") for b in ("06:00", "22:00", "23:59", "x")]
    dts = ["2026", "2026-12", "2026/12/1", "2026-12-01 03", "2026-12-01 3:04:05", "2026-12-01T03:04", "2026-02-30", "2024-02-29", "2026-13-01", "0000-01-01", " 2026-12-31 ", "2026-12-31 24:00", "x", "", "202612"]
    levels = [[1, 5, True], [None, 5, 0], [3, None, 1], [None, None, True], [5, 1, False], ["2", "3", 1], ["inf", 1, 0], [1, 2], "x", [1.5, 2.5, "yes"], [-3, 4, []]]
    saved = [{}, {"filters": {"freq": {"mode": "exc", "values": [351362500, 351087500]}, "secret": {"values": [True, None]}}, "dur": [">=", 3]},
             {"filters": {"date": {"values": ["20261212", "20261211", "20261212"]}}, "dur": ["<=", "2.5"]}, {"filters": {"x": {"values": []}}, "dur": None}, {"filters": {"x": {"values": [[1]]}}},
             {"filters": {"x": 5}}, "text", {"dur": ["==", "abc"]}, {"filters": {"a": {"mode": "inc", "values": [1, True, 1.0, "1"]}}}, {"filters": {"b": {"mode": "exc", "values": ["ab"]}}, "dur": [">=", 0]}]
    got = native(dict(pure=dict(tod=tods, in_tod=[[n, a, b] for n in names for a, b in pairs], dt=[[t, e] for t in dts for e in (False, True)], fmt=["20261212030405", "x", ""], level=levels, deserialize=saved)))
    assert got["tod"] == [key_tool.parse_time_of_day(t) for t in tods]
    assert got["in_tod"] == [key_tool.in_time_of_day(n, (a, b)) for n in names for a, b in pairs]
    assert got["dt"] == [key_tool.KeyTool.parse_dt_key(t, e) for t in dts for e in (False, True)]
    assert got["fmt"] == [key_tool.KeyTool._fmt_dt_key(k) for k in ["20261212030405", "x", ""]]
    want_levels = []
    for item in levels:
        parsed = key_tool.parse_level_filter(item)
        want_levels.append(None if parsed is None else [parsed[0], parsed[1], parsed[2], key_tool.level_filter_text(parsed)])
    assert got["level"] == want_levels
    want = []
    for item in saved:
        filters, dur = key_tool.deserialize_filters(item)
        want.append([sorted([[f, m, sorted(vs, key=repr)] for f, (m, vs) in filters.items()]), None if dur is None else [dur[0], dur[1]]])
    have = [[sorted([[f, m, sorted(vs, key=repr)] for f, m, vs in row[0]]), row[1]] for row in got["deserialize"]]
    assert have == want


FREQS = list(PLAN_BY_FREQUENCY)[:12] + [351999999, 0]


def test_loss_and_longest_gap_ranges(tmp_path):
    day = "2026-12-12"
    raw = tmp_path / "raw" / day
    edu = tmp_path / "edu" / day
    raw.mkdir(parents=True)
    edu.mkdir(parents=True)
    paths = []
    # Four received bursts: 0%, 50% (4 lost), and unknown without metadata.
    for n, missed in enumerate((0, 4, None)):
        stem = f"20261212_120000_{n:06d}_ch1_351362500_12345678"
        path = raw / (stem + ".t98raw")
        path.write_bytes(header(b"T98RAW03", 351362500, "200000001", 0) + bytes(36 * 4))
        paths.append(str(path))
        if missed is not None:
            rows = [{"type": "header"}] + [{"type": "frame", "F": 1, "missed": m} for m in (0, missed, 0, 0)]
            (edu / (stem + ".jsonl")).write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    ranges = [
        {"loss": [None, 0, False]}, {"loss": [50, 50, False]},
        {"gap": [320, None, False]}, {"gap": [None, 320, True]},
        {"loss": [None, 0, True], "gap": [320, None, False]},
        {"loss": [None, 0, True], "gap": [None, 0, True]},
    ]
    result = native(dict(data=str(tmp_path), alias=[], paths=paths, fields=["loss", "gap"], filters=ranges))
    assert result["fields"] == [[0, 0], [50, 320], [None, None]]
    assert result["passed"] == [
        [True, False, False], [False, True, False], [False, True, False],
        [True, True, True], [False, False, False], [True, False, True],
    ]


def header(magic, freq, csm, secret_byte):
    data = bytearray(52)
    data[:8] = magic
    struct.pack_into("<q", data, 8, freq)
    if magic != b"T98RAW01":
        data[32:48] = csm.encode("utf-8")[:16].ljust(16, b"\x00")
    data[48] = secret_byte
    return bytes(data)


def edu_rows(rng):
    rows = [{"type": "header"}]
    secret_bias = rng.choice([0, 1, 1])
    for n in range(rng.randrange(0, 40)):
        rows.append({"type": "frame", "F": 1, "missed": rng.choice([0, 0, 1]), "codec": rng.choice(["ambe2", "ralcwi"]),
                     "sacch": {"crcOK": rng.random() < .9, "msgType": rng.choice([0, 0, 2, 10]), "callStat": secret_bias if rng.random() < .8 else 1 - secret_bias, "userCode": rng.choice([5, 5, 9]), "makerCode": rng.choice([101, 117, 4])},
                     "rich": {"parityOK": rng.random() < .9, "M": rng.choice([1, 2, 3, 3])}})
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def build(root, rng):
    raws = []
    base_t = time.mktime((2026, 12, 12, 0, 0, 0, 0, 0, -1))
    for n in range(rng.randrange(10, 30)):
        started = base_t + rng.uniform(0, 86000)
        day = time.strftime("%Y-%m-%d", time.localtime(started))
        freq = rng.choice(FREQS)
        stem = f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(started))}_{rng.randrange(0, 999999):06d}_ch{rng.randrange(1, 90)}_{freq}_{rng.randrange(16**8):08x}"
        name = stem + rng.choice([".t98raw", ".t98raw", "_ralcwi.t98raw"]) if False else stem + ".t98raw"
        if rng.random() < .25:
            name = stem + "_ralcwi.t98raw"
            stem_edu = stem + "_ralcwi"
        else:
            stem_edu = stem
        (root / "raw" / day).mkdir(parents=True, exist_ok=True)
        path = root / "raw" / day / name
        magic = rng.choice([b"T98RAW02", b"T98RAW03", b"T98RAW03", b"T98RAW01"])
        path.write_bytes(header(magic, freq, rng.choice(["200100002", "300", "", "ab"]), rng.choice([0, 1, 2])) + bytes(36 * rng.randrange(0, 60)))
        if rng.random() < .85:
            (root / "edu" / day).mkdir(parents=True, exist_ok=True)
            (root / "edu" / day / (stem_edu + ".jsonl")).write_text(edu_rows(rng))
        raws.append(str(path))
    (root / "monitor").mkdir()
    return raws


@pytest.mark.parametrize("seed", range(10))
def test_field_values_and_filters_match_the_python(seed, tmp_path, monkeypatch):
    rng = random.Random(seed)
    raws = build(tmp_path, rng)
    keys = ["200100002,,12345", f",351362500,{format_secret_key((3 << 15) | 321)}", f",,{format_secret_key(7)},5", "300,,10-00007", "# c"]
    (tmp_path / "manual_keys.csv").write_text("csm,freq_hz,key,user\n" + "\n".join(rng.sample(keys, rng.randrange(0, 5))) + "\n")
    aliases = [["200100002", "局A"], ["ab", "局B"]]
    for attr, name in (("MANUAL_KEYS_CSV", "manual_keys.csv"),):
        monkeypatch.setattr(key_tool, attr, str(tmp_path / name))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    stub = key_tool.KeyTool.__new__(key_tool.KeyTool)
    stub.__dict__.update(tk=None, _hdr_cache={}, _sec_cache={}, _edu_path_cache={}, _edu_cache={}, alias=dict(aliases), _filters={}, _time_filter=None, _tod_filter=None, _dur_filter=None,
                         _level_filter=None, _levels=ReceptionLevels(str(tmp_path)), _size_seen={}, _raw_mtime={}, _dur_cache={})
    fields = ["date", "freq", "csm", "secret", "codec", "group", "alias", "key", "secret_type", "user", "maker", "bogus"]
    want_fields = [[stub._file_field(p, f) for f in fields] for p in raws]
    saved = [{"filters": {"secret": {"values": [True]}}}, {"filters": {"secret": {"mode": "exc", "values": [True]}, "codec": {"values": ["AMBE"]}}},
             {"filters": {"key": {"values": ["鍵未確定(秘話)"]}, "secret_type": {"values": ["通常秘話", "強化秘話"]}}, "dur": [">=", 1]},
             {"filters": {"user": {"values": [5, None]}}, "dur": ["<=", 2], "time": ["20261212000000", "20261212120000"]}, {"filters": {"group": {"values": [None, "その他"]}}, "tod": ["06:00", "18:00"]},
             {"dur": ["==", 1.5]}, {"filters": {"alias": {"values": ["別名あり"]}, "maker": {"mode": "exc", "values": [101]}}, "tod": ["22:00", "06:00"], "time": ["", "20261212180000"]}, {}]
    want_pass = []
    for item in saved:
        filters, dur = key_tool.deserialize_filters(item)
        tod = tuple(item["tod"]) if "tod" in item else None
        span = tuple(item["time"]) if "time" in item else None
        want_pass.append([stub._passes_filters(p, filters={f: (m, frozenset(v)) for f, (m, v) in filters.items()}, time_range=span, dur=dur, time_of_day=tod, level=None) for p in raws])
    got = native(dict(data=str(tmp_path), alias=aliases, paths=raws, fields=fields, filters=saved))
    assert got["fields"] == [[None if isinstance(v, float) and v != v else v for v in row] for row in want_fields]
    assert got["passed"] == want_pass
    assert any(any(r) for r in want_pass[:3])


class _Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


def test_the_filter_chip_texts_match_the_python():
    user_alias, makers = {5: "山田", 0: ""}, {101: "メーカーA", 4: ""}
    saved = [{"filters": {"freq": {"mode": "exc", "values": [351362500, 351087500]}, "secret": {"values": [True, None, False]}, "csm": {"values": ["200100002", "", "ab"]}}, "dur": [">=", 3], "time": ["20261201000000", ""]},
             {"filters": {"user": {"values": [5, 0, 7, None]}, "maker": {"mode": "exc", "values": [101, 4]}, "date": {"values": ["20261212", "20261211"]}}, "tod": ["22:00", "06:00"], "level": [3, None, True], "hide_low": True, "crc_min": 70, "crc_max": 90, "keep_unknown": False},
             {"filters": {"group": {"values": ["3R", None]}, "alias": {"values": ["別名あり"]}, "key": {"values": ["鍵確定"]}, "secret_type": {"values": ["強化秘話"]}, "codec": {"values": ["AMBE"]}}, "hide_low": True, "crc_min": 30}, {}]
    values = [[f, v] for f in ("date", "freq", "csm", "user", "maker", "secret", "group", "alias", "key", "secret_type", "codec", "bogus") for v in (None, "", "x", 0, 5, 101, 351362500, True, False, "20261212", "20261212x") if (f != "date" or isinstance(v, str) or v is None) and (f != "freq" or isinstance(v, (int, float)) or v in (None, "")) and (f not in ("user", "maker") or not isinstance(v, bool))]
    got = native(dict(texts=dict(user_alias=sorted(user_alias.items()), makers=sorted(makers.items()), values=values, filters=saved)))
    stub = key_tool.KeyTool.__new__(key_tool.KeyTool)
    stub.__dict__.update(tk=None, user_alias=user_alias, makers=makers)
    assert got["fval"] == [stub._fval_text(f, v) for f, v in values]
    want = []
    for item in saved:
        filters, dur = key_tool.deserialize_filters(item)
        stub.__dict__.update(_filters={f: (m, vs) for f, (m, vs) in filters.items()}, _time_filter=tuple(item["time"]) if "time" in item else None, _tod_filter=tuple(item["tod"]) if "tod" in item else None,
                             _dur_filter=dur, _level_filter=key_tool.parse_level_filter(item["level"]) if "level" in item else None, hidelowvar=_Var(item.get("hide_low", False)), qminvar=_Var(item.get("crc_min", 60)),
                             qmaxvar=_Var(item.get("crc_max", 100)), qunknownvar=_Var(item.get("keep_unknown", True)))
        want.append([[(c[0][0] + (":" + c[0][1] if len(c[0]) > 1 else "")), c[1]] for c in stub._filter_conditions()])
    assert got["chips"] == want
