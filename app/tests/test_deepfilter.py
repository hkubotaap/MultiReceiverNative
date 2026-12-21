# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""AI noise suppression (DeepFilterNet3) of the speaker output."""
import json

import numpy as np
import pytest

from core.audio import deepfilter, offline_render
from core.audio.deepfilter import DELAY, HOP, DeepFilter
from core.audio.recordings import AudioSettings
import std_t98_multi_audio_service as service

needs_model = pytest.mark.skipif(not deepfilter.available(), reason=f"DeepFilterNet unavailable: {deepfilter.load_error()}")


def speech_like(seconds, rms, seed=0):
    """Vowel-like 'speech': a jittered 100-150 Hz glottal pulse train through five
    vowel formant sets (a/i/u/e/o, 250 ms each) with a syllable envelope.
    DeepFilterNet keeps part of it; a plain harmonic buzz it removes entirely."""
    from scipy.signal import lfilter
    rate = deepfilter.SAMPLE_RATE
    rng = np.random.default_rng(seed)
    n = int(seconds * rate)
    f0 = 120 + 30 * np.sin(2 * np.pi * 0.7 * np.arange(n) / rate) + rng.normal(0, 1, n).cumsum() * 0.002
    source = lfilter([1], [1, -0.97], np.diff(np.floor(np.cumsum(f0 / rate)), prepend=0))
    formants = [(730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410)]
    out, seg = np.zeros(n), int(0.25 * rate)
    for i in range(0, n, seg):
        x = source[i:i + seg]
        for f in formants[(i // seg) % 5]:
            r, th = np.exp(-np.pi * 90 / rate), 2 * np.pi * f / rate
            x = lfilter([1 - r], [1, -2 * r * np.cos(th), r * r], x)
        out[i:i + seg] = x * np.sin(np.linspace(0, np.pi, len(x))) ** 0.5
    out *= rms / np.sqrt(np.mean(out ** 2))
    return np.clip(out, -32768, 32767).astype("<i2")


def run(df, pcm, block=3840):
    return b"".join(df.process(pcm[i:i + block].tobytes()) for i in range(0, len(pcm), block))


@needs_model
def test_each_block_returns_as_many_samples_and_flush_returns_the_delayed_tail():
    df = DeepFilter()
    pcm = speech_like(1.0, 2000)
    for size in (3840, 1000, 480, 7):
        assert len(df.process(pcm[:size].tobytes())) == 2 * size
    tail = np.frombuffer(df.flush(), np.int16)
    assert DELAY <= len(tail) <= DELAY + 2 * HOP
    assert np.abs(tail).max() > 0                     # the end of the sound, not silence
    assert len(df.process(pcm[:3840].tobytes())) == 2 * 3840   # the stream goes on after a flush


class DelayModel:
    """Stands in for the ONNX session: returns its input DELAY samples later and
    records the level of what it was fed."""

    def __init__(self):
        self.fed = []

    def run(self, _outputs, feeds):
        frame, state = feeds["input_frame"], feeds["states"]
        self.fed.append(frame.copy())
        line = np.concatenate([state[:DELAY], frame])
        new_state = state.copy()
        new_state[:DELAY] = line[-DELAY:]
        return line[:HOP], new_state, np.zeros(1, np.float32)


@pytest.mark.parametrize("level", [40, 600, 2500, 8000])
def test_quiet_input_is_lifted_loud_input_untouched_and_the_output_restored(monkeypatch, level):
    # DeepFilterNet silenced a weak call mixed at about -54 dBFS. Quiet audio must reach
    # the model at speech level, normal audio unchanged, and every level must come back
    # at its own level, sample-aligned with the model delay.
    model = DelayModel()
    monkeypatch.setattr(deepfilter, "_load", lambda: model)
    pcm = speech_like(3.0, level)
    out = np.frombuffer(run(DeepFilter(), pcm), np.int16).astype(float)
    fed = np.concatenate(model.fed[100:]) * 32768.0      # after the first second
    fed_rms = np.sqrt(np.mean(fed ** 2))
    if level < deepfilter.TARGET_RMS / 2:
        # the target is the level of the loudest 20 ms, as the levelling measures it
        loudest = np.sqrt((fed[: len(fed) // 960 * 960].reshape(-1, 960) ** 2).mean(axis=1)).max()
        assert 0.7 * deepfilter.TARGET_RMS < loudest < 1.3 * deepfilter.TARGET_RMS
    else:
        assert abs(fed_rms / np.sqrt(np.mean(pcm[48000:].astype(float) ** 2)) - 1) < 0.1
    lag = DELAY + HOP
    np.testing.assert_allclose(out[lag:], pcm[:len(out) - lag], atol=1.0 + 0.002 * level)


@needs_model
def test_noise_alone_is_suppressed():
    noise = (np.random.default_rng(1).standard_normal(48000 * 3) * 1500).astype("<i2")
    out = np.frombuffer(run(DeepFilter(), noise), np.int16).astype(float)[48000:]
    assert np.sqrt(np.mean(out ** 2)) < 0.25 * 1500


def test_setting_is_off_by_default_and_read_from_the_settings_file(tmp_path):
    path = tmp_path / "audio_settings.json"
    settings = AudioSettings(path, tmp_path)
    assert settings.poll(0)["ai_denoise"] is False
    path.write_text(json.dumps({"ai_denoise": True}), encoding="utf-8")
    assert AudioSettings(path, tmp_path).poll(0)["ai_denoise"] is True


class FakeFilter:
    def __init__(self):
        self.flushes = 0

    def process(self, pcm):
        return bytes(len(pcm))

    def flush(self):
        self.flushes += 1
        return b"\x01\x00" * 4


def test_speaker_output_is_filtered_only_when_switched_on_and_the_tail_waits_for_idle(monkeypatch):
    monkeypatch.setattr(service, "DeepFilter", FakeFilter)
    output = service.AudioOutputWorker(None, None, True, 1)
    burst = np.full(3840, 1000, np.int16).tobytes()
    assert output._denoise(burst) == burst and output._denoise_tail() == b""
    output.set_ai_denoise(True)
    for _ in range(100):
        if output._denoiser is not None:
            break
        service.time.sleep(.01)
    assert output._denoise(burst) == bytes(len(burst))
    output.enqueue(3, burst)                      # more audio queued: no tail yet
    assert output._denoise_tail() == b""
    output.pending_channels.clear()
    assert output._denoise_tail() == b"\x01\x00" * 4
    output.set_ai_denoise(False)
    assert output._denoiser is None and output._denoise(burst) == burst


@pytest.mark.parametrize("blocks", [[10 ** 9], [100, 3840, 5000, 120000, 7, 300000]])
def test_offline_denoiser_returns_the_input_aligned_whatever_the_blocks(monkeypatch, blocks):
    # With a model that only delays, parallel segments (preroll, lookahead past each
    # segment, the held-back end of each block, the final padding) must reassemble
    # the input exactly, at its own level.
    model = DelayModel()
    monkeypatch.setattr(deepfilter, "_load", lambda: model)
    pcm = speech_like(10.0, 300)
    od = deepfilter.OfflineDenoiser(workers=3)
    pieces, i = [], 0
    for size in blocks:
        od.add(pcm[i:i + size])
        i += size
        pieces += list(od.emit())
    od.add(pcm[i:])
    pieces += list(od.emit(final=True))
    out = np.concatenate(pieces)
    assert len(out) == len(pcm)
    np.testing.assert_allclose(out, pcm, atol=1.0)


class FakeOffline:
    def __init__(self):
        self.added = []

    def add(self, pcm):
        self.added.append(np.asarray(pcm))

    def emit(self, final=False):
        while self.added:
            yield np.zeros(len(self.added.pop(0)), np.int16)


def test_listening_tool_render_filters_only_the_48k_output_without_changing_its_length(monkeypatch):
    from core.audio import independent_ambe
    if not independent_ambe.available():
        pytest.skip("AMBE+2 decoder not available")
    monkeypatch.setattr(offline_render.deepfilter, "OfflineDenoiser", FakeOffline)
    monkeypatch.setattr(offline_render.deepfilter, "available", lambda: True)
    frames = [[bytes(np.random.default_rng(i).integers(0, 256, 9, dtype=np.uint8)) for _ in range(4)]
              for i in range(60)]
    values = dict(AudioSettings().values)
    values.update({"playback_quality_min_percent": 0})
    plain8, plain48 = offline_render.render(frames, None, 0, values, secret=False)
    on8, on48 = offline_render.render(frames, None, 0, {**values, "ai_denoise": True}, secret=False)
    np.testing.assert_array_equal(on8, plain8)            # the 8 kHz PCM stays as decoded
    assert len(on48) == len(plain48) and not on48.any()   # aligned: no delay, no tail
