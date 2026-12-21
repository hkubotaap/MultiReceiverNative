# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Recorded DJ-DP10 privacy evidence and codec-specific recording diagnostics."""
import copy
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

import key_tool
from core.analysis.recording_quality import summarize_rows
from core.analysis.ralcwi_recording import analyze_frames, inspect_privacy, read_frames
from recording_index import EDU_FIELDS_V4, RecordingIndex
from recording_quality_panel import RecordingQualityPanel
from core.protocol.voice_codec import RALCWI, UnsupportedVoiceCodecError, RALCWI_RECORDING_MESSAGE


@pytest.fixture
def calls():
    return json.loads((Path(__file__).parent / "fixtures/ralcwi_privacy_20261103.json").read_text(encoding="utf-8"))


def frames(call):
    data = bytes.fromhex(call["raw_hex"])[52:]
    return [[data[p + b:p + b + 9] for b in range(0, 36, 9)] for p in range(0, len(data), 36)]


def secondary(call):
    return [r for r in call["rows"] if (r.get("sacch") or {}).get("msgType") == 10
            and r["sacch"].get("crcOK") and r["rich"].get("parityOK")][:2]


def test_user_labelled_calls_have_distinct_privacy_evidence_despite_plain_raw_headers(calls):
    assert bytes.fromhex(calls["secret"]["raw_hex"])[48] == 1
    assert summarize_rows(calls["secret"]["rows"])["rsec"] is True
    assert summarize_rows(calls["plain"]["rows"])["rsec"] is False
    # The generic SACCH identity contract is preserved.
    assert summarize_rows(calls["secret"]["rows"])["sec"] is False


def test_privacy_report_distinguishes_recorded_evidence_from_key_recovery(calls, tmp_path):
    raw = tmp_path / "call_ralcwi.t98raw"
    edu = tmp_path / "call_ralcwi.jsonl"
    for name, call in calls.items():
        raw.write_bytes(bytes.fromhex(call["raw_hex"]))
        edu.write_text("\n".join(map(json.dumps, call["rows"])), encoding="utf-8")
        report = inspect_privacy(raw, edu)
        assert report["raw_edu_aligned"]
        assert report["privacy"] == name
        assert report["secondary_control"][name] >= 2
        assert report["key_recovered"] is False


@pytest.mark.parametrize("change", ["crc", "parity", "codec", "mode", "user", "maker"])
def test_untrusted_or_different_secondary_control_does_not_mark_a_call_secret(calls, change):
    rows = copy.deepcopy(secondary(calls["secret"]))
    for row in rows:
        if change == "crc": row["sacch"]["crcOK"] = False
        if change == "parity": row["rich"]["parityOK"] = False
        if change == "codec": row["codec"] = "ambe2"
        if change == "mode": row["rich"]["M"] = 4
        if change == "user": row["sacch"]["userCode"] = 1
        if change == "maker": row["sacch"]["makerCode"] = 100
    assert summarize_rows(rows)["rsec"] is None


def test_single_or_conflicting_control_never_establishes_a_privacy_hint(calls):
    assert summarize_rows(secondary(calls["secret"])[:1])["rsec"] is None
    assert summarize_rows(secondary(calls["secret"]) + secondary(calls["plain"]))["rsec"] is None


def listing_tool(summary, header_secret=False):
    s = SimpleNamespace(_sec_cache={"sample_ralcwi.t98raw": header_secret},
                        _edu_summary=lambda path: summary, _header_cached=lambda path: (351293750, "200427022"),
                        _edu_crc_pct=lambda path: summary["crc_pct"], _raw_duration=lambda path: summary["bursts"] * .08,
                        _edu_user_maker=lambda path: (summary["uc"], summary["mk"]),
                        _user_label=str, _crc_color=lambda pct: "green", alias={},
                        _levels=SimpleNamespace(level_db=lambda path: None))
    s._file_field = lambda path, field: key_tool.KeyTool._file_field(s, path, field)
    return s


def test_library_label_and_filter_field_use_recorded_ralcwi_evidence(calls):
    for name, expected in (("secret", "RALCWI・秘話"), ("plain", "RALCWI・平文")):
        tool = listing_tool(summarize_rows(calls[name]["rows"]))
        assert tool._file_field("sample_ralcwi.t98raw", "secret") is (name == "secret")
        assert key_tool.KeyTool._row_details(tool, "sample_ralcwi.t98raw")["secret"] == expected
    tool = listing_tool(summarize_rows(calls["plain"]["rows"]), header_secret=True)
    assert tool._file_field("sample_ralcwi.t98raw", "secret") is True


def test_v4_cache_rebuilds_ralcwi_only_and_keeps_raw_headers(calls, tmp_path):
    summary = summarize_rows(calls["secret"]["rows"])
    old = [1, 2] + [summary[k] for k in EDU_FIELDS_V4]
    path = tmp_path / "index.json"
    path.write_text(json.dumps({"version": 4, "records": {
        "a_ralcwi": {"r": [1, 2, 351293750, "200427022", False], "e": old},
        "b_ambe": {"e": old}}}), encoding="utf-8")
    index = RecordingIndex(str(path))
    assert index.header("a_ralcwi", (1, 2))[2] is False
    assert index.edu_summary("a_ralcwi", (1, 2)) is None
    assert index.edu_summary("b_ambe", (1, 2))["rsec"] is None
    index.put_edu("a_ralcwi", (1, 2), summary)
    index.save()
    assert RecordingIndex(str(path)).edu_summary("a_ralcwi", (1, 2))["rsec"] is True


@pytest.mark.parametrize("name,packets,checked,bad", [("secret", 44, 43, 13), ("plain", 55, 55, 9)])
def test_captured_quality_uses_packet_checks_and_preserves_missing_time(calls, monkeypatch, name, packets, checked, bad):
    from vendor.ambe2 import bitio
    monkeypatch.setattr(bitio, "fec_decode", lambda *args: pytest.fail("RALCWI must never use AMBE FEC"))
    call = calls[name]
    result = analyze_frames(frames(call), call["rows"])
    assert result["aligned"] and result["codec"] == RALCWI
    assert result["counts"]["packet_checked"] == checked
    assert result["counts"]["packet_bad"] == bad
    assert result["packet_check_pct"] == pytest.approx(100 * bad / checked)
    assert result["fec_pct"] is None
    assert result["duration_ms"] == (packets + result["summary"]["lost"]) * 80
    assert result["action_pct"] is None  # legacy UNAVAILABLE never measured audio suppression
    assert result["counts"]["unavailable"] == result["counts"]["voice_blocks"]


def test_missing_model_still_returns_loss_and_actions(calls, monkeypatch):
    import core.audio.ralcwi_synth as synth
    def unavailable():
        raise ImportError("test model unavailable")
    monkeypatch.setattr(synth, "model", unavailable)
    result = analyze_frames(frames(calls["secret"]), calls["secret"]["rows"])
    assert result["aligned"] and result["loss_pct"] is not None
    assert result["packet_check_pct"] is None and result["action_pct"] is None
    assert "unavailable" in result["packet_check_error"]


def test_truncated_or_ambe_raw_is_not_analyzed_as_ralcwi(calls, tmp_path):
    path = tmp_path / "test.t98raw"
    data = bytes.fromhex(calls["secret"]["raw_hex"])
    path.write_bytes(data)
    assert read_frames(path) == frames(calls["secret"])
    for bad in (data[:-1], data[:49] + b"\0" + data[50:], b"T98RAW03"):
        path.write_bytes(bad)
        with pytest.raises(ValueError): read_frames(path)
    assert analyze_frames(frames(calls["secret"]), calls["secret"]["rows"][:-1])["aligned"] is False
    assert analyze_frames(frames(calls["secret"]), calls["secret"]["rows"], cancelled=lambda: True) is None


def test_quality_panel_displays_ralcwi_numbers_and_timeline_then_switches_to_ambe(calls, tk_root):
    panel = RecordingQualityPanel(tk_root, lambda fn: fn())
    try:
        result = analyze_frames(frames(calls["secret"]), calls["secret"]["rows"])
        panel._ready(panel._generation, result)
        assert "RALCWI" in panel.status.cget("text")
        assert "パケット検査" in panel.cards["fec"].cget("text")
        assert panel.values["fec"].cget("text") == "30.2%"
        assert panel.values["actions"].cget("text") == "未評価"
        assert panel.timeline.find_all()
        from core.analysis.recording_quality import analyze_frames as ambe_analyze
        from test_recording_quality import block, row
        panel.clear()
        panel._ready(panel._generation, ambe_analyze([[block()] * 4], [row()]))
        assert panel.cards["fec"].cget("text") == "音声FEC信頼不可率"
        assert panel.values["fec"].cget("text") == "0.0%"
    finally:
        panel.destroy()


@pytest.mark.parametrize("stale", [False, True])
def test_quality_panel_loads_ralcwi_async_and_discards_stale_results(calls, tmp_path, tk_root, stale):
    call = calls["secret"]
    raw, edu = tmp_path / "sample.t98raw", tmp_path / "sample.jsonl"
    raw.write_bytes(bytes.fromhex(call["raw_hex"]))
    edu.write_text("\n".join(json.dumps(r) for r in call["rows"]), encoding="utf-8")
    queued = []
    panel = RecordingQualityPanel(tk_root, queued.append)
    evidence = SimpleNamespace(get=lambda *a, **kw: pytest.fail("RALCWI must not load AMBE evidence"))
    try:
        panel.load(raw, None, edu, codec=RALCWI, evidence_cache=evidence)
        deadline = time.monotonic() + 3
        while not queued and time.monotonic() < deadline:
            time.sleep(.01)
        assert queued
        if stale:
            panel.clear("別の録音")
        for callback in queued:
            callback()
        if stale:
            assert panel.result is None and panel.status.cget("text") == "別の録音"
        else:
            assert panel.result["codec"] == RALCWI
            assert panel.values["fec"].cget("text") == "30.2%"
    finally:
        panel.destroy()


def test_ralcwi_selection_loads_quality_without_requesting_ambe_evidence(calls, tmp_path, monkeypatch):
    loaded = []
    s = SimpleNamespace(_file_gen=1, _load_autoplay=False, _load_play_request=None,
                        info=SimpleNamespace(config=lambda **kw: None), _msg=lambda *a: None,
                        playbtn=SimpleNamespace(configure=lambda **kw: None),
                        plain_btn=SimpleNamespace(configure=lambda **kw: None),
                        play_source=SimpleNamespace(configure=lambda **kw: None),
                        quality_view=SimpleNamespace(load=lambda *a, **kw: loaded.append((a, kw))))
    path = tmp_path / "sample_ralcwi.t98raw"
    path.write_bytes(bytes.fromhex(calls["secret"]["raw_hex"]))
    monkeypatch.setattr(key_tool, "_edu_path", lambda base: "test.jsonl")
    key_tool.KeyTool._file_load_failed(s, 1, str(path), UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert loaded[0] == ((str(path), None, "test.jsonl"), {"codec": RALCWI})
