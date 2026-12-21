# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Following levels, noise/peak protection, chunk state and playback switches."""
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio.listening_agc import ListeningAgc, adjust_listening_volume


def levels(rate, amplitudes=(600, 12000, 2400), seconds=2):
    phase = np.sin(2*np.pi*250*np.arange(seconds*rate)/rate)
    return np.concatenate([(amplitude*phase).astype(np.int16) for amplitude in amplitudes])


def rms(samples):
    return np.sqrt(np.mean(np.asarray(samples, np.float64)**2))


@pytest.mark.parametrize("rate", [8000, 44100, 48000])
def test_quiet_loud_quiet_levels_follow_without_clipping_or_time_change(rate):
    source = levels(rate, seconds=4)
    result = adjust_listening_volume(source, rate)
    tails = [rms(result[int((i*4+3.6)*rate):(i*4+4)*rate]) for i in range(3)]
    # A talker change is followed slowly (word dynamics stay), within ~4 s.
    assert max(tails)/min(tails) < 1.05
    assert all(3800 < value < 4100 for value in tails)
    assert len(result) == len(source) and result.dtype == np.int16
    assert np.max(np.abs(result.astype(np.int32))) <= 30000
    np.testing.assert_array_equal(source, levels(rate, seconds=4))


@pytest.mark.parametrize("rate", [8000, 48000])
def test_chunked_output_is_exactly_whole_output_with_final_tail(rate):
    source = np.r_[levels(rate), np.arange(13, dtype=np.int16)]
    whole = adjust_listening_volume(source, rate)
    controller = ListeningAgc(rate)
    chunks = []
    size = controller.frame_samples*37
    for i in range(0, len(source), size):
        chunks.append(controller.process(source[i:i+size]))
    np.testing.assert_array_equal(np.concatenate(chunks), whole)


def test_pauses_keep_the_speech_gain_and_near_silence_is_not_boosted():
    controller = ListeningAgc()
    controller.process(levels(8000)[:16000])
    assert controller.gain > 5
    before = controller.gain
    quiet = np.tile(np.array([20, -20, 0, 30, -30], np.int16), 4800)
    controller.process(quiet)
    # The next word starts at the speech gain, not re-ramped from unity.
    assert abs(controller.gain/before-1) < 1e-9
    np.testing.assert_array_equal(controller.process(np.zeros(320, np.int16)), np.zeros(320, np.int16))


def test_quiet_recording_is_raised_like_a_loud_one():
    # Below the former absolute speech floor (RMS 200), which left it quiet.
    quiet = adjust_listening_volume(levels(8000, (200, 200, 200)))
    assert 3900 < rms(quiet[-3200:]) < 4100


def test_short_pause_does_not_change_word_level():
    phase = np.sin(2*np.pi*250*np.arange(8000)/8000)
    word = (300*phase).astype(np.int16)
    source = np.concatenate([word, np.zeros(4000, np.int16), word])
    output = adjust_listening_volume(source)
    assert abs(20*np.log10(rms(output[12000:12800])/rms(output[7200:8000]))) < .5


def test_long_weaker_passage_after_a_loud_start_is_reached_gradually():
    source = levels(8000, (12000, 1000, 1000, 1000))
    output = adjust_listening_volume(source)
    seconds = [rms(output[i*8000:(i+1)*8000]) for i in range(2, 8)]
    assert all(b > a for a, b in zip(seconds, seconds[1:]))
    assert seconds[-1] > 2500


def test_empty_short_tail_and_invalid_inputs():
    controller = ListeningAgc()
    assert controller.process(np.zeros(0, np.int16)).shape == (0,)
    assert len(controller.process(np.array([1000], np.int16))) == 1
    with pytest.raises(ValueError):
        controller.process(np.zeros((2, 160), np.int16))
    with pytest.raises(ValueError):
        controller.process(np.array([float("nan")]))
    with pytest.raises(ValueError):
        ListeningAgc(sample_rate=True)


class Variable:
    def __init__(self, value):
        self.value = value
    def get(self):
        return self.value


class Player:
    def __init__(self):
        self.chunks = []
        self.available = True
    def set_volume(self, volume):
        self.volume = volume
    def start_stream(self, rate, total, pcm=None):
        self.rate, self.total = rate, total
        self.chunks = []
        return 1
    def append(self, pcm, token=None):
        self.chunks.append(pcm.copy())
    def finish_stream(self, token=None):
        self.stream = np.concatenate(self.chunks)
    def load(self, pcm, rate):
        self.loaded, self.rate = pcm.copy(), rate
    def play(self, **kwargs):
        pass


def fake_tool():
    import key_tool
    class Tool:
        _render_and_play = key_tool.KeyTool._render_and_play
        _replay = key_tool.KeyTool._replay
        _play_key_progressive = key_tool.KeyTool._play_key_progressive
        _finish_progressive = key_tool.KeyTool._finish_progressive
        _play_key_live = key_tool.KeyTool._play_key_live
        _following_volume = key_tool.KeyTool._following_volume
        _ensure_player = lambda self: True
        _draw_spectrogram = lambda self: None
        _msg = lambda self, *args, **kwargs: None
        _post = lambda self, callback: callback()
        _start_stream_ui = lambda self, *args, **kwargs: None
        _spectrogram_progress = lambda self, *args: None
        _playing_selected = lambda self: True
        _codec = lambda self: None
        _crc_mode = lambda self: "raw"
        _current_edu_rows = lambda self, path=None: None
        _decode_failed = lambda self, gen, exc: (_ for _ in ()).throw(exc)
        _live_options = lambda self: {"listen_preserve_audio": True}
        def _apply_crc(self):
            self._cur_pcm = self._cur_raw_pcm.copy()
    tool = Tool()
    tool.normvar, tool.volvar = Variable(True), Variable(100)
    tool.followvar = Variable(True)
    tool.playbtn = SimpleNamespace(config=lambda **kwargs: None)
    tool._play, tool._decode_gen = Player(), 1
    tool._render_pending, tool._cur_play = False, None
    tool.curpath, tool.secret = None, False
    return tool


@pytest.mark.parametrize("rate", [8000, 48000])
def test_switch_off_is_exact_and_replay_never_reapplies_agc_to_its_output(rate):
    tool = fake_tool()
    source = levels(rate)
    tool._render_and_play(source, rate)
    first = tool._play.loaded.copy()
    tool._replay()
    np.testing.assert_array_equal(tool._play.loaded, first)
    tool.normvar.value = False
    tool._replay()
    np.testing.assert_array_equal(tool._play.loaded, source)
    tool.volvar.value = 50
    tool._replay()
    np.testing.assert_array_equal(tool._play.loaded, source)
    assert tool._play.volume == .5  # 手動音量は出力時だけ適用する


def immediate_threads(monkeypatch):
    import key_tool
    monkeypatch.setattr(key_tool.threading, "Thread", lambda target, **kwargs: SimpleNamespace(start=target))


@pytest.mark.parametrize("auto", [False, True])
def test_actual_progressive_normal_path_uses_one_controller(monkeypatch, auto):
    import key_tool
    immediate_threads(monkeypatch)
    tool = fake_tool()
    source = levels(8000)
    tool.frames = list(source.reshape(-1, 640))
    tool.normvar.value = auto
    tool._render_pending = True
    monkeypatch.setattr(key_tool, "decode_to_pcm", lambda frames, key, codec: np.concatenate(frames))
    tool._play_key_progressive(0, 1)
    expected = adjust_listening_volume(source) if auto else source
    np.testing.assert_array_equal(tool._play.stream, expected)
    np.testing.assert_array_equal(tool._cur_play[0], source)
    assert not tool._render_pending
    tool._replay()
    np.testing.assert_array_equal(tool._play.loaded, expected)


def test_progressive_play_starts_after_two_frames_and_then_uses_large_chunks(monkeypatch):
    import key_tool
    immediate_threads(monkeypatch)
    tool = fake_tool()
    tool.normvar.value = False
    source = levels(8000)
    tool.frames = list(source.reshape(-1, 640))
    decoded, started = [], []
    def decode(frames, key, codec):
        decoded.append(len(frames))
        return np.concatenate(frames)
    monkeypatch.setattr(key_tool, "decode_to_pcm", decode)
    tool._start_stream_ui = lambda *args, **kwargs: started.append(list(decoded))
    tool._play_key_progressive(0, 1)
    assert started == [[2]]
    assert decoded[:2] == [2, 32]
    np.testing.assert_array_equal(tool._play.stream, source)


@pytest.mark.parametrize("auto", [False, True])
def test_actual_progressive_live_path_handles_48khz_and_keeps_source(monkeypatch, auto):
    import key_tool
    immediate_threads(monkeypatch)
    tool = fake_tool()
    source8 = levels(8000)
    source48 = np.repeat(source8, 6)
    tool.frames = list(source8.reshape(-1, 640))
    tool.normvar.value = auto
    monkeypatch.setattr(key_tool, "live_max_frames", lambda *args: len(source8)//640)
    def chunks(*args, **kwargs):
        for i in range(0, len(source8), 640*25):
            yield source8[i:i+640*25], source48[i*6:(i+640*25)*6]
    monkeypatch.setattr(key_tool, "live_render_chunks", chunks)
    tool._play_key_live(0, 1)
    expected = adjust_listening_volume(source48, 48000) if auto else source48
    np.testing.assert_array_equal(tool._play.stream, expected)
    np.testing.assert_array_equal(tool._cur_play[0], source48)
    tool._replay()
    np.testing.assert_array_equal(tool._play.loaded, expected)


def test_toggle_during_render_restarts_current_source_instead_of_old_pcm():
    tool = fake_tool()
    tool._render_pending = True
    calls = []
    tool._listen_key = lambda: 123
    tool._play_key = calls.append
    tool._replay()
    assert calls == [123]


@pytest.mark.parametrize("live", [False, True])
def test_cancelled_volume_render_does_not_append_or_finish_new_stream(monkeypatch, live):
    import key_tool
    immediate_threads(monkeypatch)
    tool = fake_tool()
    source = levels(8000)
    tool.frames = list(source.reshape(-1, 640))
    class CancelledAgc(ListeningAgc):
        def process(self, pcm):
            result = super().process(pcm)
            tool._decode_gen = 2
            return result
    monkeypatch.setattr(key_tool, "ListeningAgc", CancelledAgc)
    monkeypatch.setattr(key_tool, "decode_to_pcm", lambda frames, key, codec: np.concatenate(frames))
    monkeypatch.setattr(key_tool, "live_max_frames", lambda *args: len(source)//640)
    monkeypatch.setattr(key_tool, "live_render_chunks", lambda *args, **kwargs: iter([(source, np.repeat(source, 6))]))
    if live:
        tool._play_key_live(0, 1)
    else:
        tool._play_key_progressive(0, 1)
    assert not tool._play.chunks
    assert not hasattr(tool._play, "stream")


def test_floor_crossings_do_not_switch_gain_or_pump_weak_word_endings():
    phase = np.sin(2*np.pi*250*np.arange(160)/8000+.5)
    amps = [600, 70, 90, 70, 90, 70]
    source = np.concatenate([(a*np.sqrt(2)*phase).astype(np.int16) for a in amps])
    output = adjust_listening_volume(source)
    gains = [rms(output[i*160:(i+1)*160])/rms(source[i*160:(i+1)*160]) for i in range(len(amps))]
    steps = 20*np.diff(np.log10(gains))
    # Weak endings neither freeze the initial ramp nor make it jump around.
    assert max(abs(steps)) < 2.0 and (steps > 0).all()
    assert max(abs(np.diff(steps))) < .5


def test_first_speech_after_background_does_not_jump_to_maximum_gain():
    phase = np.sin(2*np.pi*250*np.arange(160)/8000+.5)
    amps = [70, 210, 190, 210]
    source = np.concatenate([(a*np.sqrt(2)*phase).astype(np.int16) for a in amps])
    output = adjust_listening_volume(source)
    gains = [rms(output[i*160:(i+1)*160])/rms(source[i*160:(i+1)*160]) for i in range(len(amps))]
    assert max(abs(20*np.diff(np.log10(gains)))) < 3


def fixed_stream(source, rate=8000):
    import key_tool
    controller = key_tool._ListeningVolume(rate, True, False, 1.0)
    chunks = [source[:320]]+[source[i:i+640*32] for i in range(320, len(source), 640*32)]
    return np.concatenate([controller.process(chunk) for chunk in chunks]), controller


def test_fixed_mode_whole_play_is_legacy_and_stream_ends_at_whole_recording_gain():
    import key_tool
    tool = fake_tool()
    tool.followvar.value = False
    source = levels(8000)
    tool._render_and_play(source)
    np.testing.assert_array_equal(tool._play.loaded, key_tool.normalize_speech(source))
    rendered, controller = fixed_stream(source)
    gain = key_tool.normalize_gain(source)
    assert controller.gain == gain
    tail = slice(-640*20, None)
    np.testing.assert_array_equal(rendered[tail], np.clip(np.rint(source[tail].astype(float)*gain), -32768, 32767).astype(np.int16))


def test_fixed_stream_gain_is_not_set_by_a_noisy_start():
    import key_tool
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 30, 800).astype(np.int16)   # 100 ms of background
    speech = (4000*np.sqrt(2)*np.sin(2*np.pi*250*np.arange(24000)/8000)).astype(np.int16)
    source = np.r_[noise, speech]
    rendered, _ = fixed_stream(source)
    assert np.max(np.abs(rendered[:320].astype(int))) <= np.max(np.abs(noise[:320].astype(int)))
    assert np.mean(np.abs(rendered) >= 29000) < .001
    assert 3500 < rms(rendered[-8000:]) < 4500
    step = np.abs(np.diff(rendered.astype(float)))
    assert step.max() < 1.2*np.abs(np.diff(np.clip(speech*1.0, -30000, 30000))).max()


def test_live_follow_switch_regenerates_pcm_instead_of_using_other_agc_cache():
    tool = fake_tool()
    source = levels(48000)
    tool._cur_play = (source, 48000, True)
    tool.followvar.value = False
    calls = []
    tool._listen_key = lambda: 0
    tool._play_key = calls.append
    tool._replay()
    assert calls == [0]


def test_receiver_agc_is_bypassed_only_for_explicit_listening_following(monkeypatch):
    import key_tool
    tool = fake_tool()
    tool.live_mutevar = Variable(False)
    tool.live_opt_vars = {}
    monkeypatch.setattr(key_tool, "AudioSettings", lambda *args: SimpleNamespace(poll=lambda *args: {"speaker_agc": True}))
    tool.followvar.value = False
    assert key_tool.KeyTool._live_options(tool)["speaker_agc"] is True
    tool.followvar.value = True
    assert key_tool.KeyTool._live_options(tool)["speaker_agc"] is False
    tool.normvar.value = False
    assert key_tool.KeyTool._live_options(tool)["speaker_agc"] is True


def test_fixed_stream_gain_matches_whole_prefix_for_any_chunking():
    # The fixed mode keeps running statistics instead of re-joining every chunk.
    import key_tool
    rng = np.random.default_rng(5)
    source = (rng.standard_normal(30000)*np.repeat(rng.uniform(0, 3000, 75), 400)).astype(np.int16)
    controller, pos = key_tool._ListeningVolume(8000, True, False, 1.0), 0
    while pos < len(source):
        chunk = source[pos:pos+int(rng.integers(1, 2500))]
        pos += len(chunk)
        controller.process(chunk)
        wanted = key_tool.normalize_gain(source[:pos])
        if pos < key_tool._ListeningVolume.MIN_BOOST_SECONDS*8000:
            wanted = min(wanted, 1.0)
        assert controller.gain == wanted


def test_spectrogram_power_matches_scipy():
    import key_tool
    signal = pytest.importorskip("scipy.signal")
    rng = np.random.default_rng(6)
    for n in (256, 300, 8017, 40000):
        pcm = (rng.standard_normal(n)*2000).astype(np.float64)
        _f, _t, expected = signal.spectrogram(pcm, fs=8000, nperseg=256, noverlap=192)
        np.testing.assert_allclose(key_tool.spectrogram_power(pcm, 8000), expected, rtol=1e-9, atol=0)
