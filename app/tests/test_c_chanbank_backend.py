# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""高速チャネル処理 (--c-chanbank): the receiver flowgraph built around the C channel bank."""
import socket
import time

import numpy as np
import pytest

gr = pytest.importorskip("gnuradio.gr")

from core.rf import channel_bank  # noqa: E402
from core.rf.backend_config import BackendConfig, apply_band  # noqa: E402
from ipc.message_schema import FRAME_FLAG_DUAL, FRAME_FLAG_SYNC_DETECTED, FramePacket  # noqa: E402

pytestmark = pytest.mark.skipif(not channel_bank.available(), reason="chanbank library not built")

SYNC = [-3, 1, -3, 3, -3, -3, 3, 3, -1, 3]
CHANNEL_ID = 60


def _endpoint():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


@pytest.fixture
def backend(monkeypatch):
    import ipc.transport._tcp as tcp_transport
    import ipc.transport.uds_seqpacket as uds_transport
    for name in ("FRAME", "STATUS"):   # private ports: the defaults may belong to a live stack
        endpoint = _endpoint()
        for module in (tcp_transport, uds_transport):
            monkeypatch.setattr(module, f"DEFAULT_MULTI_{name}_SOCKET_PATH", endpoint, raising=False)
    import std_t98_30ch_multi_rf_backend as module
    return module


def _station_file(path, config, seconds=3.0):
    """A replay recording (channelizer input) with one 4FSK station sending frames on CHANNEL_ID."""
    rate = config.channelizer.pfb_num_channels * config.channelizer.channel_spacing
    n = config.channelizer.num_channels
    offset = (CHANNEL_ID - 1 - n // 2) * config.channelizer.channel_spacing
    rng = np.random.default_rng(5)
    frames = int(seconds * 2400 / 192) + 1
    symbols = np.concatenate([np.concatenate((SYNC, rng.choice([-3, -1, 1, 3], 192 - len(SYNC))))
                              for _ in range(frames)]).astype(float)
    up = 64
    fine = np.repeat(symbols, up)
    kernel = np.hanning(up)
    fine = np.convolve(fine, kernel / kernel.sum(), mode="same") * 315.0 + offset
    phase = 2 * np.pi * np.cumsum(fine) / (2400 * up)
    t = np.arange(int(seconds * rate)) / rate
    iq = 0.3 * np.exp(1j * np.interp(t, np.arange(len(phase)) / (2400 * up), phase))
    iq += 0.003 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    iq.astype(np.complex64).tofile(path)
    return len(t) / rate


def _run(backend, tmp_path, c_chanbank):
    config = apply_band(BackendConfig(), "351")
    replay = tmp_path / "station.cf32"
    seconds = _station_file(replay, config)
    tb = backend.test3(config=config, replay=str(replay), c_chanbank=c_chanbank)
    frames = []
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    tb.start()
    try:
        # Wait for the bank to take the whole recording (one PFB call may stay
        # buffered), not for wall time: other tests' leftover threads can hold the GIL.
        per_channel = int(seconds * 800000) // 128
        deadline = time.monotonic() + seconds + 30.0
        while time.monotonic() < deadline and tb.channel_bank.nitems_read(0) < per_channel - 2 * 312:
            time.sleep(0.1)
    finally:
        tb.stop()
        tb.wait()
    return tb, [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]


def test_frames_arrive_on_the_station_channel(backend, tmp_path):
    tb, frames = _run(backend, tmp_path, True)
    # No per-channel GNU Radio blocks: one bank block feeds the correlator.
    assert tb.channel_bank is not None and tb.simple_squelch == [] and tb.channel_gate == []
    ids = {f.channel_id for f in frames}
    assert ids == {CHANNEL_ID}
    # ~37 frames in 3 s; the chain's filters and the DC blocker take the first few hundred ms.
    assert len(frames) >= 25
    for frame in frames:
        # The loop's frame, then its re-extraction when that decides differently
        # (core/rf/frame_refine.py; the protocol service keeps the better one).
        assert len(frame.symbols) == 192 or (len(frame.symbols) == 384 and frame.flags & FRAME_FLAG_DUAL)
    # A clean station: the re-extraction agrees with the loop on nearly every frame.
    assert sum(len(frame.symbols) == 384 for frame in frames) <= 2


def test_squelch_and_band_gates_reach_the_bank(backend):
    calls = []

    class Recorder:
        def set_squelch_threshold(self, db):
            calls.append(("squelch", db))

        def set_channel_enabled(self, ch, on):
            calls.append(("enable", ch, on))

    tb = backend.test3.__new__(backend.test3)
    tb.channel_bank = Recorder()
    tb.simple_squelch = []
    tb._base_squelch, tb._current_gain, tb._reference_gain = -60.0, 30.0, 30.0
    tb._apply_squelch()
    tb._set_chain_enabled(5, False)
    assert calls == [("squelch", -60.0), ("enable", 5, False)]
    # The spectrum carries the threshold in use (gain tracking included) to the GUI.
    tb.spectrum_tap = type("Tap", (), {"squelch_db": None})()
    tb._current_gain = 22.0
    tb._apply_squelch()
    assert tb.spectrum_tap.squelch_db == -68.0


def test_the_option_reaches_the_backend_parser():
    import sys
    import std_t98_30ch_multi_rf_backend as module
    argv, sys.argv = sys.argv, ["backend", "--c-chanbank"]
    try:
        assert module._parse_args().c_chanbank
    finally:
        sys.argv = argv
