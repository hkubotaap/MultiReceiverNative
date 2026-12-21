# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""弱い局向けの復調(--weak-demod): 受信部が評価ツールと同じ設定で組み上がる。"""
import socket
from types import SimpleNamespace

import numpy as np
import pytest

gr = pytest.importorskip("gnuradio.gr")
from gnuradio import blocks  # noqa: E402

from core.rf.backend_config import BackendConfig, apply_band  # noqa: E402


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
    nothing = lambda *args: None  # noqa: E731
    monkeypatch.setattr(module, "open_source", lambda _cfg, _lo=0.0: SimpleNamespace(
        is_hackrf=False, has_agc=False, source=blocks.null_source(gr.sizeof_gr_complex),
        set_gain_mode=nothing, set_gain=nothing, set_bias=nothing))
    return module


def build(module, weak):
    return module.test3(config=apply_band(BackendConfig(), "351"), weak_demod=weak)


def test_weak_demod_uses_the_evaluated_settings(backend):
    # One flowgraph per test: a second one would find the frame port taken by the first.
    weak = build(backend, True)
    assert weak.weak_demod and weak.sync_error_threshold_ratio == backend.WEAK_SYNC_RATIO == 0.10
    energy = 74.0   # the STD-T98 sync word's sum of squares
    assert abs(weak.sync_word_corr.match_threshold - energy * 0.10) < 1e-6
    # The narrow low-pass lives in the per-channel resampler: no extra blocks per channel.
    assert len(weak.rational_resampler_2[0].taps()) > 0
    fs = weak.demod_samp_rate
    taps = np.real(np.asarray(weak.rational_resampler_2[0].taps(), dtype=complex)).ravel()
    response = np.abs(np.fft.rfft(taps, 8192))
    freqs = np.fft.rfftfreq(8192, 1 / fs)
    gain = response / response[0]
    assert gain[np.searchsorted(freqs, 1000)] > 0.9 and gain[np.searchsorted(freqs, 2600)] < 0.05
    assert np.allclose(weak.fft_filter[0].taps(), _standard_matched_filter(weak), atol=1e-7)


def _standard_matched_filter(tb):
    from firdes import make_rx_taps
    return np.asarray(make_rx_taps(tb.demod_samp_rate, 2400, 0.2, tb.filter_ntaps)) * tb.post_filt_gain


def _gain_at(tb, hz):
    taps = np.real(np.asarray(tb.rational_resampler_2[0].taps(), dtype=complex)).ravel()
    response = np.abs(np.fft.rfft(taps, 8192))
    return response[np.searchsorted(np.fft.rfftfreq(8192, 1 / tb.demod_samp_rate), hz)] / response[0]


def test_the_standard_receiver_filters_the_channel_before_the_discriminator(backend):
    standard = build(backend, False)
    assert not standard.weak_demod and standard.sync_error_threshold_ratio == backend.STANDARD_SYNC_RATIO == 0.13
    assert abs(standard.sync_word_corr.match_threshold - 74.0 * 0.13) < 1e-6
    # Flat over the signal, half amplitude at the cutoff, the raster edge removed;
    # wider than the weak-station filter so a 500 Hz carrier offset costs nothing.
    assert _gain_at(standard, 1500) > 0.97 and abs(_gain_at(standard, 2200) - 0.5) < 0.05
    assert _gain_at(standard, 3125) < 0.01
    assert backend.STANDARD_PRE_CUTOFF_HZ > backend.WEAK_PRE_CUTOFF_HZ
    assert np.allclose(standard.fft_filter[0].taps(), _standard_matched_filter(standard), atol=1e-7)


def test_the_option_reaches_the_backend_parser():
    import std_t98_30ch_multi_rf_backend as module
    import sys
    argv, sys.argv = sys.argv, ["backend", "--weak-demod"]
    try:
        assert module._parse_args().weak_demod
    finally:
        sys.argv = argv


@pytest.mark.parametrize("native", [False, True])
def test_ralcwi_override_changes_only_the_named_frequency(backend, native):
    config = apply_band(BackendConfig(), "351")
    tb = backend.test3(config=config, weak_demod=True, c_chanbank=native,
                       ralcwi_frequencies=(351287500,))
    try:
        if native:
            assert tb.channel_bank.dsp.indices == (41,)
            assert tb.channel_bank.dsp.alternate.channels == 1
            assert tb.channel_bank.dsp.primary.channels == tb.chain_count
        else:
            assert np.array_equal(tb.rational_resampler_2[41].taps(),tb._ralcwi_resampler_taps)
            taps = np.asarray(tb.rational_resampler_2[40].taps())
            assert np.array_equal(taps[:len(tb._weak_resampler_taps)],tb._weak_resampler_taps)
            assert not np.any(taps[len(tb._weak_resampler_taps):])  # GNU Radio pads the polyphase branches.
        # The override neither relaxes sync matching nor changes the other channels.
        assert tb.sync_error_threshold_ratio == backend.WEAK_SYNC_RATIO
    finally:
        tb.sync_word_corr.transport.close()
        tb.sync_word_corr.status_publisher.close()
