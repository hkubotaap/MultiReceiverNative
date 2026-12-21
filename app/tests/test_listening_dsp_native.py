# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare native listening DSP against the existing algorithms and chunk rules."""
import numpy as np
import pytest

from core.audio import listening_dsp
from core.audio.listening_agc import ListeningAgc
from core.audio.listening_enhance import ListenEnhancer


@pytest.fixture(autouse=True)
def backend():
    if listening_dsp.library() is None:
        pytest.skip("Build native listening DSP first")


def source(rate):
    rng = np.random.default_rng(341)
    n = rate * 2 + 37
    t = np.arange(n) / rate
    envelope = np.resize(np.repeat([0., 15., 300., 4000., 12000., 200., 25.], rate // 7), n)
    x = (envelope * (np.sin(2*np.pi*215*t) + .2*rng.standard_normal(n))).clip(-32768, 32767).astype(np.int16)
    x[n//2:n//2+2] = [-32768, 32767]
    return x


@pytest.mark.parametrize("rate", [8000, 48000])
@pytest.mark.parametrize("chunk", ["whole", "aligned", "irregular"])
def test_agc_pcm_and_state_match_reference(rate, chunk):
    pcm = source(rate)
    original = pcm.copy()
    a, b = ListeningAgc(rate), ListeningAgc(rate, native=False)
    step = len(pcm) if chunk == "whole" else rate // 50 * 8 if chunk == "aligned" else 317
    for start in range(0, len(pcm), step):
        got, expected = a.process(pcm[start:start+step]), b.process(pcm[start:start+step])
        np.testing.assert_array_equal(got, expected)
        assert a.started == b.started
        for name in ("gain", "level_power", "speech_seconds"):
            assert getattr(a, name) == pytest.approx(getattr(b, name), rel=2e-14, abs=1e-14)
    np.testing.assert_array_equal(pcm, original)


SETTINGS = [{}, {"listen_gain_db": 8}, {"listen_low_cut_hz": 410},
            {"listen_high_cut_hz": 1800}, {"listen_clarity_db": 9}, {"listen_compression": 80},
            {"listen_noise_percent": 60},
            dict(listen_gain_db=10, listen_low_cut_hz=300, listen_high_cut_hz=2600,
                 listen_clarity_db=8, listen_compression=75, listen_noise_percent=40)]


@pytest.mark.parametrize("rate", [8000, 48000])
@pytest.mark.parametrize("values", SETTINGS)
def test_chain_pcm_reset_reconfigure_and_tail_match_reference(rate, values):
    pcm = source(rate)[:rate//3+37]
    a, b = ListenEnhancer(rate, native=True), ListenEnhancer(rate)
    for settings in (values, values, {}, values):
        a.configure(settings)
        b.configure(settings)
        for step in (rate//25, 317):
            a.reset()
            b.reset()
            for start in range(0, len(pcm), step):
                block = pcm[start:start+step].tobytes()
                got = np.frombuffer(a.process(block), '<i2')
                expected = np.frombuffer(b.process(block), '<i2')
                np.testing.assert_array_equal(got, expected)
                for ca, cb in zip(a.stages, b.stages):
                    np.testing.assert_allclose(ca.state, cb.state, rtol=2e-12, atol=1e-9)
                if a.compressor:
                    assert a.compressor.gain == pytest.approx(b.compressor.gain, rel=2e-13)
                    assert a.compressor.level == pytest.approx(b.compressor.level, abs=2e-11)


def test_missing_optional_dsp_uses_original_algorithms(monkeypatch):
    monkeypatch.setattr(listening_dsp, "library", lambda: None)
    pcm = source(8000)
    np.testing.assert_array_equal(ListeningAgc().process(pcm), ListeningAgc(native=False).process(pcm))
    a, b = ListenEnhancer(8000, native=True), ListenEnhancer(8000)
    a.configure(SETTINGS[-1]); b.configure(SETTINGS[-1])
    assert a.process(pcm.tobytes()) == b.process(pcm.tobytes())


def test_agc_rounds_halfway_values_to_even_and_preserves_empty_input():
    a, b = ListeningAgc(), ListeningAgc(native=False)
    for controller in (a, b):
        controller.gain = .5
        controller.silence_floor = 1e9
    source = np.array([-7, -5, -3, -1, 1, 3, 5, 7], np.int16)
    np.testing.assert_array_equal(a.process(source), b.process(source))
    np.testing.assert_array_equal(a.process(source), [-4, -2, -2, 0, 0, 2, 2, 4])
    assert len(a.process(np.zeros(0, np.int16))) == 0 and a.gain == .5


@pytest.mark.parametrize("rate", [8000, 48000])
@pytest.mark.parametrize("strength", [1, 100])
def test_noise_floor_silence_resume_and_extreme_controls(rate, strength):
    pcm = source(rate)
    settings = dict(listen_gain_db=24, listen_noise_percent=strength, listen_low_cut_hz=800,
                    listen_high_cut_hz=1500, listen_clarity_db=12, listen_compression=100)
    a, b = ListenEnhancer(rate, native=True), ListenEnhancer(rate)
    a.configure(settings); b.configure(settings)
    for block in (pcm[:rate], np.zeros(rate//2, np.int16), pcm[rate:], pcm[:77]):
        expected = b.process(block.tobytes())
        assert a.process(block.tobytes()) == expected
        np.testing.assert_allclose(a.noise.noise, b.noise.noise, rtol=2e-11, atol=2e-8)
        a.reset(); b.reset()


@pytest.mark.parametrize("live", [False, True])
def test_existing_recording_replay_uses_unmodified_source_with_native_controls(monkeypatch, live):
    import key_tool
    from test_listening_agc import fake_tool, immediate_threads
    immediate_threads(monkeypatch)
    rate = 48000 if live else 8000
    pcm = source(rate)[:rate//50*40]
    pcm8 = pcm[::6] if live else pcm
    functions = listening_dsp.library
    results = []
    for enabled in (False, True):
        monkeypatch.setattr(listening_dsp, "library", functions if enabled else lambda: None)
        tool = fake_tool()
        tool._tuning = lambda: SETTINGS[-1]
        tool.frames = list(pcm8.reshape(-1, 640))
        tool._codec = lambda: None
        monkeypatch.setattr(key_tool, "decode_to_pcm", lambda frames, *args: np.concatenate(frames))
        monkeypatch.setattr(key_tool, "live_max_frames", lambda *args: len(pcm8)//640)
        monkeypatch.setattr(key_tool, "live_render_chunks", lambda *args, **kwargs: iter([(pcm8, pcm)]))
        if live:
            tool._play_key_live(0, 1)
        else:
            tool._play_key_progressive(0, 1)
        raw_source = tool._cur_play[0].copy()
        tool._replay()
        replay = tool._play.loaded.copy()
        tool._replay()
        np.testing.assert_array_equal(tool._play.loaded, replay)
        np.testing.assert_array_equal(tool._cur_play[0], raw_source)
        results.append((tool._play.stream.copy(), replay))
    for a, b in zip(results[0], results[1]):
        np.testing.assert_array_equal(a, b)
