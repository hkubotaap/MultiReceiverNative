# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""core/ui/follower_stack.RemoteSupervisor: the follower's view of a stack the C++ controller owns. Recorded service packets fed as kind 4 give the
aggregator a StackSupervisor would have; process chips arrive as kind 5; the controls only the follower originates become kind 6 calls."""
import collections
import glob
import os
import queue

import pytest

from core.pipeline import stream_recorder
from core.pipeline.multi_stack_dashboard import ProcessView
from core.pipeline.stack_supervisor import StatusAggregator
from core.ui.follower_stack import KIND_PACKET, KIND_PROCESSES, RemoteSupervisor
from ipc.message_schema import StatusPacket

RECORDINGS = sorted(glob.glob(os.path.join(os.environ.get("STD_T98_STREAM_DIR", r"D:\ai\DCR_Receiver\diagnostics\stream"), "*.bin")))


@pytest.mark.skipif(not RECORDINGS, reason="no recorded service stream")
def test_recorded_packets_build_the_same_aggregator():
    inbox, calls = collections.deque(), queue.Queue()
    remote = RemoteSupervisor(["--band", "351"], calls, inbox)
    direct = StatusAggregator()
    count = 0
    for _stamp, kind, data in stream_recorder.read_records(RECORDINGS[-1]):
        if kind != stream_recorder.SERVICE_STATUS:
            continue
        inbox.append((KIND_PACKET, bytes(data)))
        direct.apply_packet(StatusPacket.decode(bytes(data)))
        count += 1
        if count >= 1500:
            break
    assert count > 100
    remote.poll()
    assert not inbox
    assert remote.aggregator.channels.keys() == direct.channels.keys() and remote.aggregator.spectrum == direct.spectrum
    assert {k: v.rx_status for k, v in remote.aggregator.channels.items()} == {k: v.rx_status for k, v in direct.channels.items()}


def test_process_chips_and_calls():
    inbox, calls = collections.deque(), queue.Queue()
    remote = RemoteSupervisor(("--band", "351"), calls, inbox)
    rows = [dict(name="backend", python_executable="x", script_name="rf_backend.exe", pid=7, state="RUNNING", detail="ok=1", silent_seconds=0.0)]
    inbox.append((KIND_PROCESSES, rows))
    assert remote.poll() is True
    assert [v.name for v in remote.process_views] == ["backend"] and remote.process_pids == {"backend": 7}
    assert remote.set_band(467000000, 65, ["--band", "467"]) and remote.backend_args == ("--band", "467")
    assert remote.set_gain(True, 40.0, False) and remote.set_squelch(-60.0)       # the owner's own: nothing is sent back
    assert remote.capture_iq("x.cf32", 5) and remote.set_eye_channels([351200000], True) and remote.set_freq_auto(True)
    sent = []
    while not calls.empty():
        sent.append(calls.get())
    assert [c["call"] for c in sent] == ["set_band", "capture_iq", "set_eye_channels", "set_freq_auto"]
    assert sent[0] == dict(call="set_band", center=467000000.0, count=65, args=["--band", "467"])
