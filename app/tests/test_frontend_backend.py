# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The receiver with the C front end (--c-frontend): the same frames as with the GNU Radio blocks,
and the flowgraph's other readers (spectrum, recording, live controls) keep working."""
import socket
import time

import numpy as np
import pytest

gr = pytest.importorskip("gnuradio.gr")

from core.rf import channel_bank, frontend  # noqa: E402
from core.rf.backend_config import BackendConfig, apply_band  # noqa: E402
from ipc.message_schema import FRAME_FLAG_DUAL, FRAME_FLAG_SYNC_DETECTED, FramePacket  # noqa: E402

pytestmark = pytest.mark.skipif(not (channel_bank.available() and frontend.available()),
                                reason="chanbank.dll without the front end")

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
    """A replay recording (the channelizer's input rate) with one 4FSK station sending frames on CHANNEL_ID."""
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


def _run(backend, path, config, seconds, c_frontend):
    tb = backend.test3(config=config, replay=str(path), c_chanbank=True, c_frontend=c_frontend)
    assert tb.c_frontend is c_frontend
    frames = []
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    tb.start()
    try:
        time.sleep(seconds + 4.0)            # the replay is throttled to real time
    finally:
        tb.stop()
        tb.wait()
    return tb, [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]


RESULTS = {}


@pytest.mark.parametrize("c_frontend", [False, True])
def test_frames_arrive_on_the_station_channel(backend, tmp_path, c_frontend):
    # One flowgraph per test: a second one would find the frame port taken by the first.
    config = apply_band(BackendConfig(), "351")
    replay = tmp_path / "station.cf32"
    seconds = _station_file(replay, config)
    tb, frames = _run(backend, replay, config, seconds, c_frontend)
    if c_frontend:
        assert tb.pfb_channelizer_ccf_0 is None and tb._correct_iq is tb.frontend_block
    assert {f.channel_id for f in frames} == {CHANNEL_ID}
    assert len(frames) >= 25                    # ~37 frames in 3 s, minus the filters' settling time
    for frame in frames:
        assert len(frame.symbols) == 192 or (len(frame.symbols) == 384 and frame.flags & FRAME_FLAG_DUAL)
    RESULTS[c_frontend] = frames


def test_both_paths_read_the_same_frames():
    if set(RESULTS) != {False, True}:
        pytest.skip("needs both runs above")
    from core.protocol.frame_layout import decode_soft_symbols, quantize_float_symbols

    def hard(frames):
        return [tuple(quantize_float_symbols(decode_soft_symbols(f.symbols[:192]))) for f in frames]

    blocks, native = hard(RESULTS[False]), hard(RESULTS[True])
    assert abs(len(blocks) - len(native)) <= 3
    shared = len(set(blocks) & set(native))
    assert shared >= 0.9 * min(len(blocks), len(native)), (shared, len(blocks), len(native))


def _options_main_passes(monkeypatch, argv):
    """What main() hands the flowgraph class for ``argv`` (a stand-in class stops it there)."""
    import sys

    import std_t98_30ch_multi_rf_backend as module
    seen = {}

    def stop(**options):
        seen.update(options)
        raise SystemExit(0)

    monkeypatch.setattr(sys, "argv", ["backend", *argv])
    with pytest.raises(SystemExit):
        module.main(top_block_cls=stop)
    return seen


def test_main_passes_the_front_end_option_on(monkeypatch):
    monkeypatch.delenv("STD_T98_C_FRONTEND", raising=False)
    seen = _options_main_passes(monkeypatch, ["--c-chanbank", "--c-frontend"])
    assert seen["c_chanbank"] is True and seen["c_frontend"] is True
    assert "c_frontend" not in _options_main_passes(monkeypatch, ["--c-chanbank"])           # not asked for
    assert "c_frontend" not in _options_main_passes(monkeypatch, ["--c-frontend"])           # it needs the C bank


def test_the_environment_turns_the_front_end_off(monkeypatch):
    monkeypatch.setenv("STD_T98_C_FRONTEND", "0")
    assert "c_frontend" not in _options_main_passes(monkeypatch, ["--c-chanbank", "--c-frontend"])
