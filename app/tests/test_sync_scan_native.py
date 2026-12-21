# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C sync-word scan (chanbank.dll sync_scan.c) against the NumPy scan it replaces.

Whole correlators are run side by side on the same symbol batches: one with native_scan, one
with the NumPy code (vectorized and per channel). Frames sent and every piece of scan state must
be identical, including strong-channel thresholds, flywheel probes, NaN symbols and uneven inputs.
"""
import importlib.util
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from core.rf import channel_bank
from ipc.message_schema import FramePacket

pytestmark = pytest.mark.skipif(not channel_bank.available(), reason="chanbank library not built")


class Base:
    def __init__(self, **kwargs):
        pass


class SilentPublisher:
    def __init__(self, *args, **kwargs):
        pass

    def publish(self, **kwargs):
        return False

    def close(self):
        pass


class Transport:
    def __init__(self, *args, **kwargs):
        self.packets = []

    def send(self, payload):
        self.packets.append(FramePacket.decode(payload))
        return True

    def close(self):
        pass


@pytest.fixture
def module(monkeypatch):
    monkeypatch.setitem(sys.modules, "gnuradio",
                        types.SimpleNamespace(gr=types.SimpleNamespace(sync_block=Base, basic_block=Base)))
    path = Path(__file__).resolve().parents[1] / "core/rf/sync_word_correlator.py"
    spec = importlib.util.spec_from_file_location("native_scan_test_module", path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    monkeypatch.setattr(loaded, "StatusPublisher", SilentPublisher)
    monkeypatch.setattr(loaded, "UdsSeqpacketServer", Transport)
    return loaded


STATE = ("sync_detect_count", "samples_collected", "collecting", "symbols_seen", "last_frame_start",
         "prev_frame_start", "frame_missed", "best_metric", "last_metric", "last_detect_metric", "packet_inverted",
         "fly_next", "fly_left", "fly_inverted", "fly_hist_start", "fly_sent", "sequence")


def key(packet):
    return packet.sequence, packet.channel_id, packet.flags, packet.missed, packet.symbols.tobytes()


def same_state(left, right):
    for name in STATE:
        a, b = getattr(left, name), getattr(right, name)
        assert repr(a) == repr(b), name           # repr: NaN metrics compare equal, floats bit for bit
    np.testing.assert_array_equal(left.shift_matrix, right.shift_matrix)
    for a, b, filled in zip(left.packet_bufs, right.packet_bufs, left.samples_collected):
        # np.empty buffers: only the collected part holds symbols
        assert (a is None) == (b is None) and (a is None or a[:filled].tobytes() == b[:filled].tobytes())
    for a, b in zip(left.fly_hist, right.fly_hist):
        assert (a is None) == (b is None) and (a is None or a.tobytes() == b.tobytes())


def streams(rng, channels, length, word, nan=False):
    out = []
    for channel in range(channels):
        kind = channel % 5
        if kind == 0:
            stream = np.zeros(length, np.float32)                                   # closed squelch
        elif kind == 4:
            stream = (rng.normal(0, .5, length)).astype(np.float32)                   # open-squelch noise
        else:
            stream = ((rng.choice([-3., -1., 1., 3.], length) + rng.normal(0, .3 * kind, length)) / 5).astype(np.float32)
            start = 25 + 3 * channel
            for slot in range(length // 192):
                if slot % 7 in (3, 4):
                    continue                                                         # dropped syncs
                sign = -1 if (channel == 2 and slot > 6) else 1                     # polarity change
                noise = rng.normal(0, .02 * kind, 10)
                stream[start + slot * 192:start + slot * 192 + 10] = (sign * word + noise) / 5
        if nan and channel % 3 == 1:
            stream[rng.integers(0, length, 3)] = np.nan
        out.append(stream)
    return out


def pair(module, channels, ratio, flywheel, monkeypatch, gain=5):
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "1" if flywheel else "0")
    fast = module.SyncWordCorrelator(channel_count=channels, error_threshold_ratio=ratio, input_gain=gain)
    assert fast.native_scan
    references = []
    for vectorized in (True, False):
        block = module.SyncWordCorrelator(channel_count=channels, error_threshold_ratio=ratio, input_gain=gain)
        block.native_scan = False
        block.vectorized = vectorized
        references.append(block)
    return fast, references


@pytest.mark.parametrize("flywheel", [False, True])
@pytest.mark.parametrize("chunk", [1, 9, 37, 240, 5000])
@pytest.mark.parametrize("ratio", [.13, .2])
def test_native_scan_matches_numpy(module, monkeypatch, flywheel, chunk, ratio):
    channels = 15
    fast, references = pair(module, channels, ratio, flywheel, monkeypatch)
    data = streams(np.random.default_rng(chunk * 7 + int(ratio * 100)), channels, 3200, fast.sync_word)
    for start in range(0, 3200, chunk):
        parts = [stream[start:start + chunk] for stream in data]
        results = {block.work(parts, []) for block in [fast, *references]}
        assert results == {len(parts[0])}
    assert len(fast.transport.packets) > 40
    for reference in references:
        assert [key(p) for p in fast.transport.packets] == [key(p) for p in reference.transport.packets]
        same_state(fast, reference)


@pytest.mark.parametrize("seed", range(6))
def test_native_scan_with_strong_channel_thresholds_and_uneven_inputs(module, monkeypatch, seed):
    """Channel powers relax the threshold on strong channels (float32 thresholds per channel);
    every channel delivers its own symbol count per call; some symbols are NaN."""
    channels = 12
    fast, references = pair(module, channels, .13, True, monkeypatch)
    rng = np.random.default_rng(100 + seed)
    def strong_set():                            # three strong channels over the noise floor
        values = np.full(channels, 1e-6)
        values[rng.choice(channels, 3, replace=False)] = 1e-3
        return values

    powers = strong_set()
    for block in [fast, *references]:
        block.power_source = lambda: powers
    data = streams(rng, channels, 4000, fast.sync_word, nan=seed % 2 == 1)
    # strong channels: a sync word with more noise passes only the relaxed threshold
    for channel in range(channels):
        if powers[channel] > 1e-4 and channel % 5 not in (0, 4):
            data[channel] = data[channel] + rng.normal(0, .035, len(data[channel])).astype(np.float32)
    position = [0] * channels
    relaxed = 0
    while min(position) < 3700:
        parts = []
        for channel in range(channels):
            take = int(rng.integers(0, 70))
            parts.append(data[channel][position[channel]:position[channel] + take])
            position[channel] += take
        if relaxed == 30:                        # once: powers are held as peaks for 1 s
            powers[:] = strong_set()                 # the strong set moves
        for block in [fast, *references]:
            block.work(parts, [])
        relaxed += fast._thresholds is not None
    assert relaxed > 20                          # the per-channel float32 thresholds were in use
    for reference in references:
        assert [key(p) for p in fast.transport.packets] == [key(p) for p in reference.transport.packets]
        same_state(fast, reference)
    assert len(fast.transport.packets) > 20


def test_correlation_mode_keeps_the_numpy_scan(module, monkeypatch):
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "0")
    block = module.SyncWordCorrelator(channel_count=2, threshold_ratio=.8, abs_limit=4.0)
    assert not block.native_scan


def test_live_threshold_change_reaches_the_c_scan(module, monkeypatch):
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "0")
    block = module.SyncWordCorrelator(channel_count=1, error_threshold_ratio=.05)
    assert block.native_scan
    noisy = block.sync_word + 1
    block.work([noisy], [])
    assert block.sync_detect_count == [0]
    block.set_threshold_ratio(.2)
    block.work([noisy], [])
    assert block.sync_detect_count == [1]


@pytest.mark.parametrize("chunk", [7, 120, 700])
def test_rows_read_from_the_channel_bank_matrix(module, monkeypatch, chunk):
    """symbol_matrix set (as ChannelBankSink does): the C scan reads the rows, same result."""
    channels = 15
    fast, references = pair(module, channels, .13, True, monkeypatch)
    data = streams(np.random.default_rng(chunk), channels, 3000, fast.sync_word)
    rng = np.random.default_rng(chunk + 1)
    for start in range(0, 3000, chunk):
        counts = [int(rng.integers(0, chunk + 1)) for _ in range(channels)]
        matrix = np.full((channels + 2, chunk + 5), np.nan, dtype=np.float32)    # spare rows/columns
        parts = []
        for channel in range(channels):
            part = data[channel][start:start + counts[channel]]
            matrix[channel, :len(part)] = part
            parts.append(matrix[channel, :len(part)].copy())
        fast.symbol_matrix = matrix
        fast.work(parts, [])
        fast.symbol_matrix = None
        for reference in references:
            reference.work(parts, [])
    assert len(fast.transport.packets) > 20
    for reference in references:
        assert [key(p) for p in fast.transport.packets] == [key(p) for p in reference.transport.packets]
        same_state(fast, reference)


def _transmitters_reference(block, module):
    """_transmitters as it was before the spur table (one _spur_related_reference per pair)."""
    power = block._power_db
    num_channels = min(int((block.ghost_plan or {}).get("num_channels", block.channel_count)), len(power))
    p = power[:num_channels]
    left = np.r_[-np.inf, p[:-1]]
    right = np.r_[p[1:], -np.inf]
    maxima = np.flatnonzero((p >= left) & (p >= right))
    peaks = []
    for index in maxima[np.argsort(-p[maxima])]:
        index = int(index)
        if not any(p[kept] >= p[index] + module.GHOST_MARGIN_DB and block._spur_related_reference(kept, index)
                   for kept in peaks):
            peaks.append(index)
    return peaks


@pytest.mark.parametrize("seed", range(8))
def test_spur_table_and_transmitters_match_the_per_pair_reference(module, monkeypatch, seed):
    monkeypatch.setenv("STD_T98_FLYWHEEL_PROBE", "0")
    rng = np.random.default_rng(seed)
    channels = int(rng.choice([30, 97, 126]))
    block = module.SyncWordCorrelator(channel_count=channels, error_threshold_ratio=.13)
    for _ in range(6):
        block.ghost_plan = {"spacing_hz": float(rng.choice([6250.0, 12500.0])), "center_index": int(rng.integers(0, channels)),
                            "num_channels": int(rng.integers(channels // 2, channels + 1)),
                            "spur_step_hz": rng.choice([56250.0, None, 50000.0]),
                            "lo_channels": float(rng.choice([0.0, 8.0, -3.5, rng.normal(0, 10)]))}
        for strong in range(channels):
            for weak in range(channels):
                assert block._spur_related(strong, weak) == block._spur_related_reference(strong, weak)
        for _ in range(20):
            block._power_db = rng.normal(-60, 12, channels)
            block._power_db[rng.integers(0, channels, 3)] += 40
            block._strong_peaks = None
            assert block._transmitters() == _transmitters_reference(block, module)
