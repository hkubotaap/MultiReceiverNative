# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare the optimized scanner with the original scalar receive behavior."""
import importlib.util
from pathlib import Path
import sys
import types

import numpy as np
import pytest

from ipc.message_schema import FramePacket


class Base:
    def __init__(self, **kwargs):
        pass


class SilentPublisher:
    def __init__(self, *args, **kwargs): pass
    def publish(self, **kwargs): return False
    def close(self): pass


class Transport:
    def __init__(self, *args, **kwargs): self.packets = []
    def send(self, payload):
        self.packets.append(FramePacket.decode(payload))
        return True
    def close(self): pass


@pytest.fixture
def block_module(monkeypatch):
    # The scalar reference below has no flywheel probe; flywheel tests turn it on.
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "0")
    monkeypatch.setitem(sys.modules, "gnuradio", types.SimpleNamespace(gr=types.SimpleNamespace(sync_block=Base, basic_block=Base)))
    path = Path(__file__).resolve().parents[1]/"core/rf/sync_word_correlator.py"
    spec = importlib.util.spec_from_file_location("vector_sync_test_module",path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module,"StatusPublisher",SilentPublisher)
    monkeypatch.setattr(module,"UdsSeqpacketServer",Transport)
    return module


def scalar_work(block, arrays):
    for channel, data in enumerate(arrays):
        for raw in data:
            symbol = float(raw)
            if block.abs_limit is not None:
                symbol = min(block.abs_limit,max(-block.abs_limit,symbol))
            if block.collecting[channel]:
                block._append_symbol(channel,symbol)
                continue
            history = block.shift_registers[channel]
            history[:-1] = history[1:]
            history[-1] = symbol
            metric = block._sync_metric(channel)
            block._update_metric_stats(channel,metric)
            if block._sync_detected(channel,metric):
                block.sync_detect_count[channel] += 1
                block._start_collection(channel,history.copy())


@pytest.mark.parametrize("mode",["sse","correlation"])
@pytest.mark.parametrize("chunk",[1,7,31,192,4096])
def test_packets_and_partial_collection_match_original(block_module, mode, chunk):
    config = {"error_threshold_ratio":.2} if mode == "sse" else {"threshold_ratio":.8,"abs_limit":4.0}
    fast = block_module.SyncWordCorrelator(channel_count=3,**config)
    reference = block_module.SyncWordCorrelator(channel_count=3,**config)
    rng = np.random.default_rng(17)
    arrays = []
    for channel in range(3):
        stream = rng.choice([-3.,-1.,1.,3.],1500).astype(np.float32)
        for offset in (19+channel,271+channel,666+channel,1440):
            stream[offset:offset+10] = fast.sync_word
        arrays.append(stream)
    for start in range(0,len(arrays[0]),chunk):
        parts = [data[start:start+chunk] for data in arrays]
        assert fast.work(parts,[]) == len(parts[0])
        scalar_work(reference,parts)
    actual = fast.transport.packets
    expected = reference.transport.packets
    assert [(p.sequence,p.channel_id,p.symbols.tobytes()) for p in actual] == [(p.sequence,p.channel_id,p.symbols.tobytes()) for p in expected]
    assert fast.sync_detect_count == reference.sync_detect_count
    assert fast.samples_collected == reference.samples_collected
    assert fast.collecting == reference.collecting
    for left,right in zip(fast.shift_registers,reference.shift_registers):
        np.testing.assert_array_equal(left,right)
    assert fast.best_metric == reference.best_metric
    assert fast.last_metric == reference.last_metric


@pytest.mark.parametrize("mode",["sse","correlation"])
@pytest.mark.parametrize("chunk",[1,20,37,500])
def test_all_channel_fast_path_matches_per_channel_scan(block_module, mode, chunk):
    """97ch-like mix: idle (zero), noise, and framed channels with dropped syncs."""
    config = {"error_threshold_ratio":.2} if mode == "sse" else {"threshold_ratio":.8,"abs_limit":4.0}
    channels = 24
    fast = block_module.SyncWordCorrelator(channel_count=channels,input_gain=5,**config)
    reference = block_module.SyncWordCorrelator(channel_count=channels,input_gain=5,**config)
    reference.vectorized = False
    rng = np.random.default_rng(23)
    arrays = []
    for channel in range(channels):
        if channel % 3 == 0:
            stream = np.zeros(2600,np.float32)                                   # closed squelch
        else:
            stream = (rng.choice([-3.,-1.,1.,3.],2600) + rng.normal(0,.6,2600)).astype(np.float32) / 5
        if channel % 3 == 2:
            start = 40 + channel
            for slot in range(12):
                if slot not in (4,7,8):                                         # dropped syncs
                    stream[start+slot*192:start+slot*192+10] = fast.sync_word / 5
            stream[2300+channel:2310+channel] = fast.sync_word / 5               # new transmission
        arrays.append(stream)
    for start in range(0,2600,chunk):
        parts = [data[start:start+chunk] for data in arrays]
        assert fast.work(parts,[]) == reference.work(parts,[]) == len(parts[0])
    key = lambda p: (p.sequence,p.channel_id,p.missed,p.symbols.tobytes())
    assert [key(p) for p in fast.transport.packets] == [key(p) for p in reference.transport.packets]
    assert len(fast.transport.packets) > 20 and any(p.missed for p in fast.transport.packets)
    for name in ("sync_detect_count","samples_collected","collecting","symbols_seen","last_frame_start",
                 "frame_missed","best_metric","last_metric"):
        assert getattr(fast,name) == getattr(reference,name), name
    np.testing.assert_array_equal(fast.shift_matrix,reference.shift_matrix)


@pytest.mark.parametrize("mode",["sse","correlation"])
def test_uneven_input_lengths_match_per_channel_scan(block_module, mode):
    """Channels deliver different symbol counts per call (timing loops drift)."""
    config = {"error_threshold_ratio":.2} if mode == "sse" else {"threshold_ratio":.8,"abs_limit":4.0}
    channels = 12
    fast = block_module.SyncWordCorrelator(channel_count=channels,input_gain=5,**config)
    reference = block_module.SyncWordCorrelator(channel_count=channels,input_gain=5,**config)
    reference.vectorized = False
    rng = np.random.default_rng(5)
    streams = []
    for channel in range(channels):
        stream = (rng.choice([-3.,-1.,1.,3.],3000) + rng.normal(0,.5,3000)).astype(np.float32) / 5
        if channel % 4 == 0:
            stream[:] = 0
        for slot in range(0,14):
            if channel % 2 and slot not in (5,9):
                stream[30+channel+slot*192:40+channel+slot*192] = fast.sync_word / 5
        streams.append(stream)
    position = [0] * channels
    while min(position) < 2700:
        parts = []
        for channel in range(channels):
            take = int(rng.integers(0, 60))                 # 0..59 symbols, independently per channel
            parts.append(streams[channel][position[channel]:position[channel]+take])
            position[channel] += take
        fast.work(parts,[])
        reference.work(parts,[])
    key = lambda p: (p.sequence,p.channel_id,p.missed,p.symbols.tobytes())
    assert [key(p) for p in fast.transport.packets] == [key(p) for p in reference.transport.packets]
    assert len(fast.transport.packets) > 20
    for name in ("sync_detect_count","samples_collected","collecting","symbols_seen","last_frame_start",
                 "frame_missed","best_metric","last_metric"):
        assert getattr(fast,name) == getattr(reference,name), name
    np.testing.assert_array_equal(fast.shift_matrix,reference.shift_matrix)


def test_each_input_is_consumed_independently(block_module):
    block = block_module.SyncWordCorrelator(channel_count=3,error_threshold_ratio=.2,batch_symbols=240)
    consumed = []
    block.consume = lambda port, count: consumed.append((port, count))
    assert block.forecast(4096, 3) == [240, 0, 0]       # waits on input 0 only
    parts = [np.zeros(240,np.float32), np.zeros(251,np.float32), np.zeros(0,np.float32)]
    assert block.general_work(parts, []) == 0
    assert consumed == [(0,240),(1,251),(2,0)]           # surplus on a faster channel never piles up
    assert block.symbols_seen == [240, 251, 0]


def test_live_threshold_change(block_module):
    block = block_module.SyncWordCorrelator(channel_count=1,error_threshold_ratio=.05)
    noisy = block.sync_word + 1
    block.work([noisy],[])
    assert block.sync_detect_count == [0]
    block.set_threshold_ratio(.2)
    block.work([noisy],[])
    assert block.sync_detect_count == [1]
    with pytest.raises(ValueError):
        block.set_threshold_ratio(0)


def test_idle_shortcut_and_fused_gain_preserve_packet_symbols(block_module):
    fast = block_module.SyncWordCorrelator(channel_count=1,error_threshold_ratio=.2,input_gain=5)
    reference = block_module.SyncWordCorrelator(channel_count=1,error_threshold_ratio=.2)
    for _ in range(3):
        data = np.zeros(192,np.float32)
        fast.work([data],[])
        scalar_work(reference,[data])
    assert fast.last_metric == reference.last_metric
    assert fast.best_metric == reference.best_metric
    symbols = np.concatenate((fast.sync_word, np.ones(182,np.float32)))
    fast.work([symbols/5],[])
    scalar_work(reference,[symbols])
    assert [p.symbols.tobytes() for p in fast.transport.packets] == [p.symbols.tobytes() for p in reference.transport.packets]


def _three_frame_call(rng, damaged=1):
    """Noise, then three back-to-back 192-symbol frames; frame ``damaged``
    has a noisy sync word (SSE 18.75 > threshold 14.8), so no detection."""
    sync = np.array([-3,1,-3,3,-3,-3,3,3,-1,3], dtype=np.float32)
    frames = []
    for index in range(3):
        body = rng.choice([-3.0, -1.0, 1.0, 3.0], 192).astype(np.float32)
        body[:10] = sync
        if index == damaged:
            body[[1, 4, 8]] += 2.5
        frames.append(body)
    lead = np.zeros(37, dtype=np.float32) + 0.1
    return np.concatenate([lead, *frames, np.full(300, 0.1, dtype=np.float32)]), frames


@pytest.mark.parametrize("chunk", [1, 17, 240, 10000])
def test_flywheel_probe_cuts_the_missed_slot(block_module, monkeypatch, chunk):
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "1")
    data, frames = _three_frame_call(np.random.default_rng(4))
    block = block_module.SyncWordCorrelator(channel_count=2, error_threshold_ratio=0.2)
    for start in range(0, len(data), chunk):
        part = data[start:start+chunk]
        block.work([part, np.zeros(len(part), np.float32)], [])
    packets = block.transport.packets
    probes = [p for p in packets if p.flags & block_module.FRAME_FLAG_FLYWHEEL]
    detected = [p for p in packets if p.flags & block_module.FRAME_FLAG_SYNC_DETECTED]
    # Frames 0 and 2 detected; slot 1 probed once, then the 0.1-level tail
    # after frame 2 (an open squelch) once as its slot 1.
    assert len(detected) == 2 and [p.missed for p in probes] == [1, 1]
    assert probes[0].channel_id == 1
    assert np.array_equal(probes[0].symbols, block_module.encode_soft_symbols(frames[1]))
    assert detected[1].missed == 1                    # loss accounting unchanged


@pytest.mark.parametrize("env,probes", [(None, True), ("0", False)])
def test_flywheel_probe_is_on_unless_disabled(block_module, monkeypatch, env, probes):
    if env is None:
        monkeypatch.delenv("STD_T98_FLYWHEEL_PROBE", raising=False)
    else:
        monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", env)
    data, _ = _three_frame_call(np.random.default_rng(4))
    block = block_module.SyncWordCorrelator(channel_count=1, error_threshold_ratio=0.2)
    block.work([data], [])
    assert any(p.flags & block_module.FRAME_FLAG_FLYWHEEL for p in block.transport.packets) == probes
