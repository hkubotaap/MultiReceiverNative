# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""受信信号の記録: 受信を続けたままチャンネライザ入力を指定秒数ファイルに書く(--replay 形式)。"""
import json
import os
import time
from types import SimpleNamespace

import numpy as np
import pytest

from ipc.message_schema import ControlIqCapturePacket, STATUS_SOURCE_RF, StatusPacket


def test_the_control_packet_round_trips_a_unicode_path():
    packet = ControlIqCapturePacket(60.0, r"D:\データ\iq_capture\20261011_180000.cf32")
    assert ControlIqCapturePacket.decode(packet.encode()) == packet
    for bad in (ControlIqCapturePacket(0.0, "x"), ControlIqCapturePacket(4000.0, "x"), ControlIqCapturePacket(5.0, "")):
        with pytest.raises(ValueError):
            bad.encode()
    with pytest.raises(ValueError):
        ControlIqCapturePacket.decode(packet.encode()[:-1])


def test_the_aggregator_keeps_the_capture_state():
    from core.pipeline.stack_supervisor import StatusAggregator
    aggregator = StatusAggregator()
    packet = StatusPacket.from_dict(0, 0, STATUS_SOURCE_RF, 0, {"iq_capture": {"state": "done", "path": "a.cf32"}})
    assert aggregator.apply_packet(packet) and aggregator.iq_capture["state"] == "done"


gr = pytest.importorskip("gnuradio.gr")
from gnuradio import blocks  # noqa: E402


def test_capture_writes_the_requested_seconds_and_a_replay_sidecar(tmp_path):
    import std_t98_30ch_multi_rf_backend as backend
    rate = 200_000.0
    top = gr.top_block()
    source = blocks.vector_source_c((np.arange(1000) % 7).astype(np.complex64).tolist(), True)
    throttle = blocks.throttle(gr.sizeof_gr_complex, rate)
    sink = blocks.file_sink(gr.sizeof_gr_complex, backend._closed_sink_path(), False)
    sink.close()
    top.connect(source, throttle, sink)
    tb = SimpleNamespace(iq_capture=sink, _iq_capture_timer=None, iq_capture_rate=rate,
                         rf_freq=351_331_250.0, num_channels=97, freq_err_offset=1460.0)
    states = []
    top.start()
    try:
        time.sleep(0.3)                                  # closed sink: nothing written
        path = tmp_path / "iq" / "cap.cf32"
        backend.test3.start_iq_capture(tb, path, 0.5, publish=states.append)
        deadline = time.time() + 5
        while (not states or states[-1]["state"] != "done") and time.time() < deadline:
            time.sleep(0.05)
    finally:
        top.stop()
        top.wait()
    assert [s["state"] for s in states] == ["recording", "done"]
    samples = np.fromfile(path, dtype=np.complex64)
    assert 0.3 * rate < len(samples) < 0.8 * rate and states[-1]["bytes"] == path.stat().st_size
    meta = json.loads((tmp_path / "iq" / "cap.cf32.json").read_text(encoding="utf-8"))
    assert meta["sample_rate"] == rate and meta["center_hz"] == 351_331_250.0 and meta["num_channels"] == 97


def test_capture_is_refused_while_replaying(tmp_path):
    import std_t98_30ch_multi_rf_backend as backend
    with pytest.raises(RuntimeError):
        backend.test3.start_iq_capture(SimpleNamespace(iq_capture=None), tmp_path / "x.cf32", 1.0)
