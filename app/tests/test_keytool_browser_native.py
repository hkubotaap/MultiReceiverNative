# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_browser.exe (keytool/browser.cpp): the rows the recording list shows for a query, and deleting, against key_tool.py's functions."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_keytool_filters_native as base  # noqa: E402

key_tool = base.key_tool
NATIVE = base.NATIVE
EXE = next((p for p in (NATIVE / "bin" / "keytool_browser.exe", NATIVE / "build" / "keytool_browser.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_browser.exe is not built")


def run(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def python_rows(stub, paths, query):
    """the list as KeyTool shows it: filter by date, hide low CRC, sort, the quick row and the filled-in details"""
    files = [p for p in paths if not query.get("date") or key_tool._name_date(p) == query["date"]]
    if query.get("hide_low"):
        kept = []
        for p in files:
            pct = stub._edu_crc_pct(p)
            if pct is None:
                if not query.get("keep_unknown", True):
                    continue
            elif pct < query.get("crc_min", 60) or pct > query.get("crc_max", 100):
                continue
            kept.append(p)
        files = kept
    files = key_tool.sort_files(files, lambda p: stub._sort_value(p, query.get("sort", "time")), query.get("descending", True))
    rows = []
    for p in files:
        cells = list(key_tool.recording_row(p, stub._raw_duration(p)))
        d = stub._row_details(p)
        cells[4], cells[5], cells[6], cells[7], cells[8], cells[9], cells[10] = d["csm"], d["uc"], d["secret"], d["crc"], d["loss"], d["gap"], d["level"]
        if "ch" in d:
            cells[1], cells[2] = d["ch"], d["freq"]
        rows.append({"path": p, "cells": cells, "color": d["color"]})
    return rows


def make_stub(tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, "MANUAL_KEYS_CSV", str(tmp_path / "manual_keys.csv"))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    stub = key_tool.KeyTool.__new__(key_tool.KeyTool)
    stub.__dict__.update(tk=None, _hdr_cache={}, _sec_cache={}, _edu_path_cache={}, _edu_cache={}, alias={}, user_alias={}, makers={}, _filters={}, _time_filter=None, _tod_filter=None, _dur_filter=None,
                         _level_filter=None, _levels=base.ReceptionLevels(str(tmp_path)), _size_seen={}, _raw_mtime={}, _dur_cache={})
    return stub


@pytest.mark.parametrize("seed", range(6))
def test_the_list_matches_the_python(seed, tmp_path, monkeypatch):
    rng = random.Random(900 + seed)
    raws = base.build(tmp_path, rng)
    (tmp_path / "manual_keys.csv").write_text("csm,freq_hz,key,user\n")
    stub = make_stub(tmp_path, monkeypatch)
    paths = [str(p) for p in sorted(Path(tmp_path / "raw").rglob("*.t98raw"))]
    day = key_tool._name_date(raws[0])
    queries = [{}, {"sort": "crc", "descending": False}, {"date": day, "sort": "freq"}, {"hide_low": True, "crc_min": 80, "keep_unknown": False, "sort": "csm"}, {"hide_low": True, "crc_min": 0, "crc_max": 70, "sort": "dur", "descending": True}]
    for query in queries:
        got = run(dict(data=str(tmp_path), query=query))
        want = python_rows(stub, paths, query)
        assert [r["path"] for r in got["rows"]] == [r["path"] for r in want], query
        assert got["rows"] == want, query
        assert got["dates"] == sorted({key_tool._name_date(p) for p in paths if key_tool._name_date(p)}, reverse=True)


def test_deleting_removes_the_recordings_and_their_files(tmp_path, monkeypatch):
    rng = random.Random(77)
    raws = base.build(tmp_path, rng)
    stub = make_stub(tmp_path, monkeypatch)
    victims = raws[:3]
    groups = {v: key_tool.recording_files(v) for v in victims}
    got = run(dict(data=str(tmp_path), query={}, remove=victims, fake_recycle=True))
    assert not any(Path(p).exists() for files in groups.values() for p in files)
    assert [r["path"] for r in got["after"]] == [r["path"] for r in got["rows"] if r["path"] not in victims]
    assert got["error"] == "" and got["deleted"] >= 3


def test_the_info_text_matches_the_python(tmp_path, monkeypatch):
    rng = random.Random(5)
    raws = base.build(tmp_path, rng)
    stub = make_stub(tmp_path, monkeypatch)
    for path in raws[:8]:
        got = run(dict(data=str(tmp_path), query={}, info=path))["info"]
        lines = [stub._edu_crc_summary(path), stub._user_maker_text(path)]
        note = stub._data_comm_note(path)
        if note:
            lines.append(note)
        assert got == "\n".join(lines), path


def test_the_value_lists_match_the_python(tmp_path, monkeypatch):
    rng = random.Random(31)
    base.build(tmp_path, rng)
    (tmp_path / "manual_keys.csv").write_text("csm,freq_hz,key,user\n")
    stub = make_stub(tmp_path, monkeypatch)
    paths = [str(p) for p in sorted(Path(tmp_path / "raw").rglob("*.t98raw"))]
    stub.__dict__.update(files=key_tool.sort_files(paths, lambda p: stub._sort_value(p, "time"), True), user_alias={}, makers={}, _filters={})
    got = run(dict(data=str(tmp_path), query={}, values=["freq", "csm", "user", "secret", "maker", "codec", "group"]))["values"]
    for column, field in (("freq", "freq"), ("csm", "csm"), ("uc", "user"), ("secret", "secret")):
        want = [[v, stub._value_label(column, v) if False else None, n] for v, n in stub._column_values(column)]
        assert [(e[0], e[2]) for e in got[field]] == [(w[0], w[2]) for w in want], field
    for field in ("maker", "codec", "group"):
        from collections import Counter
        counts = Counter(stub._file_field(p, field) for p in paths)
        assert {json.dumps(e[0]): e[2] for e in got[field]} == {json.dumps(k): v for k, v in counts.items()}, field
        assert [e[1] for e in got[field]] == [stub._fval_text(field, e[0]) for e in got[field]]


def test_csm_candidates_include_aliases_and_more_than_sixty_stations(tmp_path):
    folder = tmp_path / "raw" / "2026-12-12"
    folder.mkdir(parents=True)
    csms = [str(200000000 + n) for n in range(75)]
    for n, csm in enumerate(csms):
        path = folder / f"20261212_120000_{n:06d}_ch1_351362500_12345678.t98raw"
        path.write_bytes(base.header(b"T98RAW03", 351362500, csm, 0) + bytes(36))
    (tmp_path / "csm_alias.csv").write_text(
        "csm,alias\n" + "".join(f"{csm},局{n}\n" for n, csm in enumerate(csms)), encoding="utf-8"
    )
    values = run(dict(data=str(tmp_path), query={}, values=["csm"]))["values"]["csm"]
    assert len(values) == 75
    assert {v[0] for v in values} == set(csms)
    assert all(label == f"局{csms.index(csm)}  ({csm})" and count == 1 for csm, label, count in values)


def test_loss_range_is_applied_to_the_browser_listing(tmp_path):
    folder = tmp_path / "raw" / "2026-12-12"
    folder.mkdir(parents=True)
    path = folder / "20261212_120000_000001_ch1_351362500_12345678.t98raw"
    path.write_bytes(base.header(b"T98RAW03", 351362500, "200000001", 0) + bytes(36))
    assert len(run(dict(data=str(tmp_path), query={}))['rows']) == 1
    for field in ("loss", "gap"):
        assert run(dict(data=str(tmp_path), query={field: [None, 0, False]}))['rows'] == []
        assert len(run(dict(data=str(tmp_path), query={field: [None, 0, True]}))['rows']) == 1


def test_live_insertions_keep_the_visible_recording_at_the_same_offset():
    cases = [
        dict(before=["a", "b", "c"], after=["new", "a", "b", "c"], scroll=0, height=20),
        dict(before=["a", "b", "c"], after=["x", "y", "a", "b", "c"], scroll=25, height=20),
        dict(before=["a", "b", "c"], after=["a", "b", "c", "new"], scroll=25, height=20),
        dict(before=["a", "b", "c"], after=["a", "new", "b", "c"], scroll=45, height=20),
        dict(before=["a", "b", "c"], after=["a", "c"], scroll=25, height=20),
        dict(before=[], after=["new"], scroll=0, height=20),
    ]
    assert run(dict(scroll_cases=cases))["scroll"] == [20, 65, 25, 65, 25, 0]


def test_permit_list_search_and_filters():
    cells = ["200000001", "東京営業所", "12,13", "1234", "3R15", "ON", "貸出 ABC", "5", "2026-12-15 12:00", "2026-12-01"]
    cases = [
        {}, {"search": "東京 3r15 abc"}, {"search": "東京　12"},
        {"search": "大阪"}, {"search": "東京", "column": 1}, {"search": "東京", "column": 0},
        {"secret": 1}, {"secret": 2}, {"secret": 3}, {"alias": 1}, {"alias": 2},
        {"search": "200000001", "secret": 1, "alias": 1},
        {"search": "200000001", "secret": 2, "alias": 1},
    ]
    requests = [dict(cells=cells, **case) for case in cases]
    requests += [dict(cells=["200000002", "", "", "", "", "任意", "", "0", "—", "不明"], alias=2, secret=3)]
    assert run(dict(permit_search_cases=requests))["matches"] == [
        True, True, True, False, True, False, True, False, False, True, False, True, False, True,
    ]


@pytest.mark.parametrize("change", ["edu_update", "edu_delete", "edu_create", "raw_grow", "raw_delete"])
def test_reused_filter_cache_observes_recording_changes(tmp_path, change):
    raw = tmp_path / "raw" / "2026-12-12"
    edu = tmp_path / "edu" / "2026-12-12"
    raw.mkdir(parents=True)
    edu.mkdir(parents=True)
    stem = "20261212_120000_000001_ch1_351362500_12345678"
    path = raw / (stem + ".t98raw")
    path.write_bytes(base.header(b"T98RAW03", 351362500, "200000001", 0) + bytes(36 * 4))
    metadata = edu / (stem + ".jsonl")
    rows = [{"type": "frame", "F": 1, "missed": 0} for _ in range(4)]
    if change != "edu_create":
        metadata.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    replacement = tmp_path / "replacement"
    target = metadata
    action = {}
    if change == "edu_update":
        rows[1]["missed"] = 4
        replacement.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    elif change == "edu_create":
        replacement.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    elif change == "raw_grow":
        target = path
        replacement.write_bytes(path.read_bytes() + bytes(36))
    elif change == "raw_delete":
        target = path
    action["to"] = str(target)
    if change not in ("edu_delete", "raw_delete"):
        # Windows can give back-to-back, equal-size writes the same timestamp.
        # The cache contract detects size or mtime changes, so make this explicit.
        stamp = target.stat().st_mtime_ns if target.exists() else replacement.stat().st_mtime_ns
        os.utime(replacement, ns=(stamp + 1_000_000_000, stamp + 1_000_000_000))
        action["from"] = str(replacement)
    got = run(dict(data=str(tmp_path), query={"loss": [None, 0, False]}, repeat=2, cached_repeat=True, relist_changes=[action]))
    assert len(got["rows"]) == (0 if change == "edu_create" else 1)
    assert len(got["relisted"]) == (1 if change == "edu_create" else 0)
    assert got["relisted"] == got["fresh_relisted"]


def test_cached_condition_changes_match_fresh_listings(tmp_path,monkeypatch):
    paths=base.build(tmp_path,random.Random(48))
    day=key_tool._name_date(paths[0])
    queries=[{'date':day},{'sort':'dur','descending':False},{'hide_low':True,'crc_min':80},
             {'loss':[None,15,True]},{'gap':[0,400,False]},
             {'filters':{'codec':{'mode':'inc','values':['RALCWI']}}},{'sort':'time','descending':False},{}]
    result=run(dict(data=str(tmp_path),query={},repeat=2,cached_repeat=True,cached_queries=queries))
    for query,got in zip(queries,result['cached_queries']):
        assert got['rows']==run(dict(data=str(tmp_path),query=query))['rows']


def test_live_metadata_only_change_invalidates_completed_row(tmp_path):
    folder=tmp_path/'raw/2026-12-12';folder.mkdir(parents=True)
    stem='20261212_120000_000001_ch1_351362500_12345678'
    path=folder/(stem+'.t98raw')
    path.write_bytes(base.header(b'T98RAW03',351362500,'200000001',0)+bytes(36*4))
    edu=tmp_path/'edu/2026-12-12';edu.mkdir(parents=True)
    target=edu/(stem+'.jsonl')
    target.write_text('\n'.join(json.dumps(dict(type='frame',F=1,missed=0)) for _ in range(4)))
    replacement=tmp_path/'updated.jsonl'
    replacement.write_text(json.dumps(dict(type='frame',F=1,missed=4))+'\n')
    raw_stamp=path.stat().st_mtime_ns
    result=run(dict(data=str(tmp_path),query=dict(date='20261212'),
                    live_edu_update=[{'from':str(replacement),'to':str(target)}]))
    assert path.stat().st_mtime_ns==raw_stamp
    assert result['live']==result['fresh']
    assert result['rows']!=result['live']


def test_a_live_update_gives_the_rows_of_a_fresh_listing(tmp_path, monkeypatch):
    """recordings that appear (and grow) while the list is open: the quiet update shows what a listing from scratch shows"""
    rng = random.Random(7)
    raws = base.build(tmp_path, rng)
    day = key_tool._name_date(raws[0])
    in_day = [p for p in raws if key_tool._name_date(p) == day and Path(p).parent.name == f"{day[:4]}-{day[4:6]}-{day[6:]}"]
    assert in_day, "the tree has no recording of the day in its folder"
    source = Path(in_day[0])
    folder = source.parent
    new_name = day + "_235959_999999_ch7_351362500_deadbeef.t98raw"
    grown = Path(in_day[-1])
    adds = [{"from": str(source), "to": str(folder / new_name)}, {"from": str(source), "to": str(grown)}]   # a new recording, and one that was replaced by a bigger file
    got = run(dict(data=str(tmp_path), query=dict(date=day), live_add=adds))
    assert any(row["path"].endswith(new_name) for row in got["live"]), "the new recording did not show"
    assert got["live"] == got["fresh"]
    assert got["live_version"] >= 1
    assert got["candidates_before_live"] > 0
    assert got["candidates_after_live"] == got["candidates_before_live"]
