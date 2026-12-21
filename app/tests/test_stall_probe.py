# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""処理の一時停止の内訳: Python が止まった時間・処理ごとの時間・その記録の文。"""
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.pipeline import stall_probe  # noqa: E402
from app.perf_monitor import StallBreakdown  # noqa: E402


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.setattr(stall_probe, "ENABLED", True)
    stall_probe.snapshot_and_reset()
    stall_probe._blocks.clear()
    yield stall_probe
    stall_probe._blocks.clear()
    stall_probe.snapshot_and_reset()


def test_disabled_decorator_returns_the_function_untouched(monkeypatch):
    monkeypatch.setattr(stall_probe, "ENABLED", False)

    def work():
        return 1
    assert stall_probe.timed("x")(work) is work
    assert stall_probe.start(lambda report: None) is False
    stall_probe.note_max("frame_delay_ms", 5)
    assert "frame_delay_ms" not in stall_probe.snapshot_and_reset()["extra"]


def test_timed_work_records_calls_longest_call_and_gaps(probe):
    @probe.timed("spectrum")
    def work(seconds):
        time.sleep(seconds)
        return 7
    assert work(0.01) == 7
    time.sleep(0.12)                     # nobody called the block for a while
    work(0.05)
    report = probe.snapshot_and_reset()
    block = report["blocks"]["spectrum"]
    assert block["calls"] == 2 and 45 <= block["max_ms"] < 200 and block["gap_ms"] >= 100
    assert probe.snapshot_and_reset()["blocks"]["spectrum"]["calls"] == 0


def test_note_max_keeps_the_largest_value(probe):
    for value in (3.0, 120.5, 40.0):
        probe.note_max("frame_delay_ms", value)
    assert probe.snapshot_and_reset()["extra"] == {"frame_delay_ms": 120.5}


def test_the_probe_sees_python_held_by_one_long_call(probe):
    threading.Thread(target=probe._probe, daemon=True).start()
    time.sleep(0.1)
    probe.snapshot_and_reset()
    started = time.perf_counter()
    sum(range(40_000_000))               # one C call: keeps the GIL the whole time
    held = time.perf_counter() - started
    time.sleep(0.05)
    lag = probe.snapshot_and_reset()["lag_ms"]
    assert held > 0.2 and lag >= held * 1000 * 0.6


def test_breakdown_names_the_slow_block():
    breakdown = StallBreakdown(log_path=None)
    report = {"lag_ms": 1600.0, "gc_ms": 2.0, "extra": {},
              "blocks": {"dqpsk_scan": {"calls": 3, "busy_ms": 1700, "max_ms": 1580.0, "gap_ms": 10},
                         "spectrum": {"calls": 9, "busy_ms": 20, "max_ms": 5.0, "gap_ms": 1650.0}}}
    breakdown.feed(10.0, {"backend": (1.0, report)})
    breakdown.feed(10.1, {"backend": (1.0, report)})          # the same report is not counted twice
    assert breakdown.received == 1
    text = breakdown.events[-1][1]
    assert text.startswith("RF受信部: Pythonが 1.60秒 止まった（1回の処理が長い: DQPSK全ch監視 1.58秒）")
    rows = breakdown.rows()
    assert rows[0][0] == "RF受信部" and rows[0][1] == 1600.0 and rows[0][3] == ("DQPSK全ch監視", 1580.0)


@pytest.mark.parametrize("report, expected", [
    ({"lag_ms": 900.0, "gc_ms": 850.0, "blocks": {}, "extra": {}}, "ガベージコレクション 0.85秒"),
    ({"lag_ms": 900.0, "gc_ms": 0.0, "blocks": {"sync_correlator": {"max_ms": 20.0}}, "extra": {}},
     "計っている処理はどれも短い"),
    ({"lag_ms": 10.0, "gc_ms": 0.0, "blocks": {"spectrum": {"max_ms": 2.0, "gap_ms": 1200.0}}, "extra": {}},
     "受信データの流れが 1.20秒 途切れた"),
])
def test_breakdown_causes(report, expected):
    breakdown = StallBreakdown(log_path=None)
    breakdown.feed(0.0, {"backend": (1.0, report)})
    assert expected in breakdown.events[-1][1]


def test_frame_delay_and_quiet_reports(tmp_path):
    breakdown = StallBreakdown(log_path=tmp_path / "stalls.log")
    breakdown.feed(0.0, {"protocol": (1.0, {"lag_ms": 5.0, "gc_ms": 0, "blocks": {}, "extra": {"frame_delay_ms": 1800.0}})})
    assert "フレームが最大 1.80秒 遅れて届いた" in breakdown.events[-1][1]
    breakdown.feed(1.0, {"protocol": (2.0, {"lag_ms": 5.0, "gc_ms": 0, "blocks": {}, "extra": {"frame_delay_ms": 30.0}})})
    assert breakdown.received == 1
    assert "フレームの遅れ 最大 1800 ms" in breakdown.rows()[0][4]
    logged = (tmp_path / "stalls.log").read_text(encoding="utf-8").splitlines()
    assert len(logged) == 2 and "1.80秒" in logged[0] and logged[1].strip().startswith('protocol {"lag_ms"')


def test_aggregator_keeps_the_latest_timing_per_process():
    from core.pipeline.stack_supervisor import StatusAggregator
    from ipc.message_schema import STATUS_SOURCE_AUDIO, StatusPacket
    aggregator = StatusAggregator()
    packet = StatusPacket.from_dict(0, 0, STATUS_SOURCE_AUDIO, 0, {"timing": {"lag_ms": 12.0, "blocks": {}}})
    assert aggregator.apply_packet(packet) is False
    assert aggregator.timing["audio"][1]["lag_ms"] == 12.0


def test_a_summary_line_every_minute_shows_measuring_works(tmp_path):
    log = tmp_path / "stalls.log"
    breakdown = StallBreakdown(log_path=log)
    report = {"lag_ms": 25.0, "gc_ms": 3.0, "extra": {"frame_delay_ms": 90.0},
              "blocks": {"sync_correlator": {"max_ms": 40.0}, "spectrum": {"max_ms": 2.0, "gap_ms": 30.0}}}
    assert breakdown.summary(0.0) is None                    # starts the minute
    for second in range(1, 61):
        breakdown.feed(float(second), {"backend": (second, report), "protocol": (second, report)})
    assert breakdown.summary(30.0) is None
    line = breakdown.summary(60.0, "RF処理 100.0%")
    assert line.startswith("1分間の最大: RF受信部 停止25ms GC3ms 最長同期検出40ms 途切れ30ms（報告60）")
    assert "プロトコル処理 停止25ms" in line and "フレーム遅れ90ms" in line and line.endswith("RF処理 100.0%")
    assert log.read_text(encoding="utf-8").count("1分間の最大") == 1 and breakdown.received == 0


def test_rf_stages_are_logged_each_minute_but_never_named_as_the_stall(tmp_path):
    import json
    log = tmp_path / "stalls.log"
    breakdown = StallBreakdown(log_path=log)
    report = {"lag_ms": 5.0, "gc_ms": 0.0, "extra": {},
              "blocks": {"chanbank": {"calls": 5, "busy_ms": 800.0, "max_ms": 400.0},
                         "rf.sync": {"calls": 10, "busy_ms": 700.0, "max_ms": 399.0},
                         "rf.lookback": {"calls": 2, "busy_ms": 300.0, "max_ms": 380.0}}}
    breakdown.summary(0.0)
    for second in range(1, 61):
        breakdown.feed(float(second), {"backend": (second, report)})
    assert breakdown.events[-1][1] == "RF受信部: chanbank の1回の処理が 0.40秒"
    assert breakdown.rows()[0][3] == ("chanbank", 400.0)
    line = breakdown.summary(60.0)
    assert "最長chanbank400ms" in line
    busy = [row for row in log.read_text(encoding="utf-8").splitlines() if row.strip().startswith("backend busy ")]
    assert len(busy) == 1
    data = json.loads(busy[0].strip()[len("backend busy "):])
    assert data["reports"] == 60
    assert list(data["blocks"]) == ["chanbank", "rf.sync", "rf.lookback"]       # largest total first
    assert data["blocks"]["rf.lookback"] == {"calls": 120, "busy_ms": 18000.0, "max_ms": 380.0}
    # The next minute starts from zero.
    breakdown.feed(61.0, {"backend": (61, report)})
    breakdown.summary(120.0)
    last = [row for row in log.read_text(encoding="utf-8").splitlines() if row.strip().startswith("backend busy ")][-1]
    assert json.loads(last.strip()[len("backend busy "):])["blocks"]["chanbank"]["calls"] == 5


def test_the_rf_stages_are_timed_when_measuring(monkeypatch):
    """With STD_T98_TIMING=1 the correlator, the C bank and the frame selector record their stages
    (timed() is applied at import, so check the decorators rather than re-importing the modules)."""
    import inspect
    pytest.importorskip("gnuradio")
    from core.rf.channel_bank import ChannelDsp
    from core.rf.dual_demod import DualFrameSelector
    from core.rf.sync_word_correlator import SyncWordCorrelator
    from core.rf import sync_lookback
    for function, label in ((sync_lookback.find_sync_burst, "rf.lb_find"),
                            (sync_lookback.decode_sync_burst, "rf.lb_decode"),
                            (sync_lookback.BurstCombiner.combine, "rf.lb_combine"),
                            (sync_lookback._extrapolated_burst, "rf.lb_extrap"),
                            (sync_lookback._list_decode_soft, "rf.lb_listdec")):
        assert f'@timed("{label}")' in inspect.getsource(function).splitlines()[0], function
    for cls, name, label in ((SyncWordCorrelator, "process_symbols", "rf.sync"),
                             (SyncWordCorrelator, "_detected_sync_burst", "rf.lb_detected"),
                             (SyncWordCorrelator, "_lookback_note", "rf.lb_note"),
                             (SyncWordCorrelator, "_maybe_lookback", "rf.lookback"),
                             (SyncWordCorrelator, "_with_refined", "rf.refine"),
                             (SyncWordCorrelator, "_finish_collection", "rf.frame"),
                             (ChannelDsp, "process", "rf.dsp"),
                             (DualFrameSelector, "flush", "rf.select")):
        assert f'@timed("{label}")' in inspect.getsource(getattr(cls, name)).splitlines()[0], (cls, name)


def test_the_minute_line_carries_the_sdr_ring_backlog_and_overflows_when_reported(tmp_path):
    log = tmp_path / "stalls.log"
    breakdown = StallBreakdown(log_path=log)
    report = {"lag_ms": 5.0, "gc_ms": 0.0, "blocks": {"spectrum": {"max_ms": 2.0, "gap_ms": 30.0}},
              "extra": {"sdr_ring_ms": 12.0, "sdr_overflows": 2}}
    breakdown.summary(0.0)
    for second in range(1, 61):
        later = dict(report, extra={"sdr_ring_ms": 12.0 + (second == 30) * 85.0, "sdr_overflows": 2 + (second > 40)})
        breakdown.feed(float(second), {"backend": (second, later)})
    line = breakdown.summary(60.0)
    assert "途切れ30ms リング待ち97ms あふれ累計3（報告60）" in line
    # A backend without the ring (replay, remote IQ) keeps the old line.
    plain = StallBreakdown(log_path=None)
    plain.summary(0.0)
    plain.feed(1.0, {"backend": (1, {"lag_ms": 5.0, "gc_ms": 0.0, "blocks": {}, "extra": {}})})
    assert "リング待ち" not in plain.summary(60.0)
