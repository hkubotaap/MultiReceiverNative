# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Loss, FEC and recorded playback diagnostics must not become a CRC score."""
import json
import time
from dataclasses import replace

import numpy as np
import pytest

from core.analysis.recording_quality import analyze_frames, gap_values, load_rows, summarize_rows
from recording_quality_panel import RecordingQualityPanel
from recording_index import RecordingIndex
from vendor.ambe2 import bitio


def row(missed=0, mode=3, parity=True, actions=None):
    result = {"type": "frame", "F": 1, "missed": missed,
              "rich": {"M": mode, "parityOK": parity}, "sacch": {"crcOK": True}}
    if actions is not None:
        result["playback"] = {"actions": actions, "scope": "saved_pcm"}
    return result


def block(bad=False):
    c = bitio.encode_u((0, 0, 0, 0))
    if bad:
        c[0] ^= 15
        assert bitio.fec_decode(c).failure
    return bitio.c_to_dibit36(c)


def test_crc_100_still_counts_internal_loss_but_not_first_row_or_global_seq():
    rows = [row(12), row(2), row(0)]
    for r, seq in zip(rows, (1, 100, 900)):
        r["seq"] = seq
    summary = summarize_rows(rows)
    assert summary["crc_pct"] == 100
    assert summary["lost"] == 2 and summary["max_missed"] == 2
    assert gap_values(summary, 3) == (40, 160)
    assert gap_values(summary, 4) == (None, None)


@pytest.mark.parametrize("value", [None, -1, True, "0"])
def test_unrecorded_or_invalid_loss_is_unknown(value):
    assert gap_values(summarize_rows([row(), row(value)])) == (None, None)


def test_malformed_json_and_old_recordings_never_become_loss_zero(tmp_path):
    path = tmp_path / "broken.jsonl"
    path.write_text(json.dumps(row()) + '\n{"incomplete":', encoding="utf-8")
    rows, malformed = load_rows(path)
    assert malformed == 1
    assert gap_values(summarize_rows(rows, malformed)) == (None, None)
    old = row()
    del old["missed"]
    assert gap_values(summarize_rows([old])) == (None, None)


def test_fec_denominator_excludes_data_and_unknown_allocations_and_preserves_gaps():
    good, bad = block(), block(True)
    frames = [[good] * 4, [bad, good, good, good], [good] * 4, [good] * 4]
    rows = [row(mode=4), row(3, mode=2), row(parity=False), row(mode=3)]
    result = analyze_frames(frames, rows)
    assert result["counts"]["voice_blocks"] == 6
    assert result["counts"]["fec_bad"] == 1
    assert result["fec_pct"] == pytest.approx(100 / 6)
    assert result["counts"]["nonvoice"] == 6 and result["counts"]["unknown"] == 4
    assert result["counts"]["missing"] == 12
    assert result["duration_ms"] == (4 + 3) * 80
    assert result["action_pct"] is None
    assert result["runs"][0] == (0, 4, "nonvoice")


def test_soft_fec_is_validated_and_invalid_codeword_falls_back_to_hard():
    good, bad = block(), block(True)
    valid = row()
    valid["soft_fec"] = {"blocks": (good * 4).hex()}
    result = analyze_frames([[good] * 4], [valid])
    assert result["counts"]["soft_used"] == 4 and result["fec_pct"] == 0
    invalid = row()
    invalid["soft_fec"] = {"blocks": (bad * 4).hex()}
    fallback = analyze_frames([[good] * 4], [invalid])
    assert fallback["counts"]["soft_rejected"] == 4 and fallback["fec_pct"] == 0


def test_actions_are_distinct_from_natural_silence_and_partial_logs_are_unknown():
    frames = [[block()] * 4] * 2
    rows = [row(actions=["SILENCE", "REPEAT", "MUTED", "VOICE"]),
            row(actions=["FORCED_MUTE"] * 4)]
    result = analyze_frames(frames, rows)
    assert result["action_pct"] == 75 and result["max_action_ms"] == 80
    assert result["counts"]["forced_mute"] == 4
    assert result["fec_pct"] == 0  # receiving clean bits does not rule out playback muting
    partial = analyze_frames(frames, [rows[0], row()])
    assert partial["action_pct"] is None and partial["counts"]["action_known"] == 4
    assert analyze_frames(frames, [row()])["aligned"] is False


def test_v1_cache_keeps_headers_but_rebuilds_edu_summaries(tmp_path):
    path = tmp_path / "index.json"
    path.write_text(json.dumps({"version": 1, "records": {"a": {
        "r": [100, 200, 351200000, "123", False], "e": [10, 20, 1, 1, 1, 1, 1, None, None]}}}), encoding="utf-8")
    index = RecordingIndex(str(path))
    assert index.header("a", (100, 200)) == (351200000, "123", False)
    assert index.edu_summary("a", (10, 20)) is None
    summary = summarize_rows([row(), row(1)])
    index.put_edu("a", (10, 20), summary)
    index.save()
    assert RecordingIndex(str(path)).edu_summary("a", (10, 20)) == summary


def test_user_code_counts_voice_sacch_type_1_but_not_other_types():
    def coded(msg_type, user):
        r = row()
        r["sacch"].update(msgType=msg_type, userCode=user, makerCode=0)
        return r
    assert summarize_rows([coded(1, 317), coded(1, 317), coded(10, 5), coded(10, 5), coded(10, 5)])["uc"] == 317
    assert summarize_rows([coded(10, 5)])["uc"] is None


def test_v2_cache_rebuilds_edu_summaries_only_from_the_msg_type_day(tmp_path):
    path = tmp_path / "index.json"
    edu = [10, 20, 1, 1, 1, 1, 1, None, None, 1, 0, 0, 0, 0]
    path.write_text(json.dumps({"version": 2, "records": {
        "20261028_120000_000000_ch1_351200000_a": {"e": edu},
        "20261029_120000_000000_ch1_351200000_b": {"r": [100, 200, 351200000, "123", True], "e": edu}}}),
        encoding="utf-8")
    index = RecordingIndex(str(path))
    assert index.edu_summary("20261028_120000_000000_ch1_351200000_a", (10, 20)) is not None
    assert index.edu_summary("20261029_120000_000000_ch1_351200000_b", (10, 20)) is None
    assert index.header("20261029_120000_000000_ch1_351200000_b", (100, 200)) == (351200000, "123", True)


def test_loss_and_gap_sort_by_number_with_unknown_last():
    from types import SimpleNamespace
    from key_tool import KeyTool, sort_files
    summaries = {"clean": summarize_rows([row(), row()]),
                 "loss": summarize_rows([row(), row(5)]),
                 "old": summarize_rows([row(None), row(None)])}
    tool = SimpleNamespace(_raw_duration=lambda path: .16, _edu_summary=summaries.get)
    for column in ("loss", "gap"):
        values = lambda path: KeyTool._sort_value(tool, path, column)
        assert sort_files(list(summaries), values, False) == ["clean", "loss", "old"]
        assert sort_files(list(summaries), values, True) == ["loss", "clean", "old"]


def test_quality_panel_rejects_callback_after_selection_change(tmp_path, tk_root, monkeypatch):
    import threading
    import recording_quality_panel as ui
    raw, edu = tmp_path / "test.t98raw", tmp_path / "test.jsonl"
    raw.write_bytes(b"test")
    edu.write_text(json.dumps(row()), encoding="utf-8")
    entered, release = threading.Event(), threading.Event()
    queued = []
    original = ui.analyze_frames

    def blocked(*args):
        entered.set()
        assert release.wait(3)
        return original(*args)

    monkeypatch.setattr(ui, "analyze_frames", blocked)
    panel = ui.RecordingQualityPanel(tk_root, queued.append)
    try:
        panel.load(raw, [[block()] * 4], edu)
        assert entered.wait(1)
        panel.clear("次の録音")
        release.set()
        deadline = time.monotonic() + 1
        while not queued and time.monotonic() < deadline:
            time.sleep(.01)
        for fn in queued:
            fn()
        assert panel.result is None and panel.status.cget("text") == "次の録音"
    finally:
        release.set()
        panel.destroy()


def test_quality_panel_shows_numbers_timeline_and_unrecorded_actions(tk_root):
    panel = RecordingQualityPanel(tk_root, lambda fn: fn())
    try:
        frames = [[block()] * 4, [block(True)] * 4]
        result = analyze_frames(frames, [row(), row(3)])
        panel._ready(panel._generation, result)
        assert panel.values["loss"].cget("text") == "60.0%"
        assert panel.values["gap"].cget("text") == "240 ms"
        assert panel.values["fec"].cget("text") == "50.0%"
        assert panel.values["actions"].cget("text") == "未記録"
        corrected, voice = result["counts"].get("fec_distance_nonzero", 0), result["counts"]["voice_blocks"]
        assert f"FEC訂正あり（ビット誤りあり）{corrected:,} / 音声 {voice:,} ×20ms" in panel.counts.cget("text")
        assert panel.timeline.find_all()
        panel.clear()
        panel._ready(panel._generation - 1, result)
        assert panel.result is None and panel.values["loss"].cget("text") == "—"
        panel.load("no_raw", [], None)
        assert "品質不明" in panel.status.cget("text")
    finally:
        panel.destroy()


def test_recording_worker_snapshots_playback_actions_without_changing_source_packet(tmp_path):
    from core.audio.recordings import RecordingWorker
    from test_voice_playback import packet
    worker = RecordingWorker()
    actions = ["VOICE", "SILENCE", "REPEAT", "FORCED_MUTE"]
    source = packet()
    try:
        worker.submit(source, np.zeros(640, np.int16), {"data_dir": str(tmp_path)}, time.time(),
                      playback={"actions": actions, "reason": "Playing"})
        actions[:] = ["MUTED"] * 4
    finally:
        worker.close()
    assert "playback" not in source.quality
    path = next((tmp_path / "edu").rglob("*.jsonl"))
    saved = load_rows(path)[0][0]["playback"]
    assert saved == {"actions": ["VOICE", "SILENCE", "REPEAT", "FORCED_MUTE"],
                     "reason": "Playing", "scope": "saved_pcm"}


def test_voice_decoder_reports_silence_repeat_and_key_wait():
    from test_voice_playback import FakeEngine, packet, playback
    engine = FakeEngine()
    decoder = playback(engine)
    decoder.decode(packet(), options={"speaker_agc": False})
    assert decoder.recording_actions == ["VOICE"] * 4
    engine.action = "SILENCE"
    decoder.decode(packet(), options={"speaker_agc": False})
    assert decoder.recording_actions == ["SILENCE"] * 4
    engine.action = "REPEAT"
    decoder.decode(packet(), options={"speaker_agc": False})
    assert decoder.recording_actions == ["REPEAT"] * 4
    secret = replace(packet(), call_stat=1)
    decoder.decode(secret, key=0)
    assert decoder.recording_actions == ["FORCED_MUTE"] * 4


def test_enhanced_secret_msg_type_2_counts_as_trusted_secret_control():
    def coded(msg_type, call_stat, user=191):
        r = row()
        r["sacch"].update(msgType=msg_type, callStat=call_stat, userCode=user, makerCode=0)
        return r
    enhanced = summarize_rows([coded(2, 1)]*5+[coded(30, 1)])
    assert enhanced["sec"] is True and enhanced["ext"] is True and enhanced["uc"] == 191
    normal = summarize_rows([coded(1, 1)]*3)
    assert normal["sec"] is True and normal["ext"] is False
    plain = summarize_rows([coded(1, 0)]*3+[coded(2, 1)])
    assert plain["sec"] is False and plain["ext"] is False
    assert summarize_rows([coded(10, 1)])["sec"] is None


def test_v3_cache_keeps_summaries_before_the_msg_type_day_and_rebuilds_later_ones(tmp_path):
    path = tmp_path / "index.json"
    edu = [10, 20, 1, 1, 1, 1, 1, None, None, 1, 0, 0, 0, 0]
    path.write_text(json.dumps({"version": 3, "records": {
        "20261028_120000_000000_ch1_351200000_a": {"e": edu},
        "20261101_213238_000000_ch46_351312500_b": {"e": edu}}}), encoding="utf-8")
    index = RecordingIndex(str(path))
    kept = index.edu_summary("20261028_120000_000000_ch1_351200000_a", (10, 20))
    assert kept is not None and kept["sec"] is None and kept["ext"] is False
    assert index.edu_summary("20261101_213238_000000_ch46_351312500_b", (10, 20)) is None
