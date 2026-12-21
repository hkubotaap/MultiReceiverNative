# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live playback: the speech AGC holds on error blocks, and poor reception is attenuated
(0.5 s window, hysteresis, 30 ms ramps) instead of cut to silence over a 2 s window."""
import numpy as np

from core.audio.ambe_adapter import FecResult
from core.audio.reception_quality import ReceptionQuality
from core.audio.voice_playback import AGC_HOLD_ERRORS, SpeechAgc, VoicePlayback
from test_voice_playback import FakeEngine, packet


def test_held_blocks_keep_the_gain_and_the_envelope():
    agc = SpeechAgc(1.0)
    noise = np.full(640, 1000, np.int16)
    out = agc.process(noise, hold=[True] * 4)
    assert agc.gain == 1.0 and agc.env == 0.0 and np.array_equal(out, noise)
    agc.process(noise, hold=[False] * 4)
    assert agc.gain > 1.0


def test_error_heavy_and_concealed_blocks_do_not_move_the_gain():
    for errors, action, moves in ((AGC_HOLD_ERRORS, "VOICE", False), (0, "REPEAT", False), (0, "VOICE", True)):
        engine = FakeEngine()
        engine.action = action
        decoder = VoicePlayback(engine, lambda _block, e=errors: FecResult(b"\0" * 7, 0, e), agc_gain=1.0)
        decoder.decode(packet(), options={"noise_suppression": False})
        assert (decoder.agc.gain != 1.0) is moves, (errors, action)


def test_short_window_follows_the_last_half_second():
    q = ReceptionQuality()
    assert q.short_percent is None
    for _ in range(10):
        q.observe({"missed": 0}, [False] * 4)
    assert q.short_percent == 100 and q.percent == 100
    q.observe({"missed": 3}, [False] * 4)            # 12 lost blocks, then 4 good
    assert q.short_percent == 100 * 13 / 25
    assert q.percent > q.short_percent                # the 2 s display rate moves slower


def run(bad_sequence, options):
    state = {"bad": False}
    decoder = VoicePlayback(FakeEngine(), lambda _b: FecResult(b"\0" * 7, 4 if state["bad"] else 0, 4 if state["bad"] else 0))
    steps = []
    for bad in bad_sequence:
        state["bad"] = bad
        pcm, _ = decoder.decode(packet(missed=0), options=options)
        steps.append(dict(pcm=pcm, reason=decoder.last_reason, actions=list(decoder.recording_actions),
                          percent=decoder.reception.short_percent, low=decoder.quality_low))
    return steps


OPTIONS = {"playback_quality_min_percent": 70, "speaker_agc": False, "noise_suppression": False}


def test_poor_reception_fades_down_mutes_and_comes_back_without_a_hard_cut():
    steps = run([False] * 8 + [True] * 10 + [False] * 10, OPTIONS)
    reasons = [s["reason"] for s in steps]
    attenuated = [s for s in steps if s["reason"] == "Reception attenuated"]
    assert attenuated and all(0 < s["pcm"][-1] < 1000 for s in attenuated)
    muted = [s for s in steps if s["reason"] == "Reception muted" and not np.any(s["pcm"])]
    assert muted and all(s["actions"] == ["FORCED_MUTE"] * 4 for s in muted)
    assert reasons[-1] == "Playing" and steps[-1]["pcm"][-1] == 1000
    # Constant input: every level change is a ramp (at most 1000/240 per sample), never a step.
    out = np.concatenate([s["pcm"] for s in steps]).astype(int)
    assert np.max(np.abs(np.diff(out))) <= 6
    # Hysteresis: back to full level only at the minimum + 10 points.
    for s in steps[18:]:
        if s["low"]:
            assert s["percent"] < 80
        else:
            assert s["percent"] >= 80


def test_slightly_poor_reception_is_only_attenuated_and_never_muted():
    # One bad packet in three: the 0.5 s rate settles around 67%, just below the minimum.
    steps = run(([False] * 2 + [True]) * 10, OPTIONS)
    assert any(s["reason"] == "Reception attenuated" for s in steps)
    assert all(s["reason"] != "Reception muted" for s in steps)
    assert all(np.any(s["pcm"]) for s in steps)


def test_listening_and_a_zero_minimum_never_attenuate():
    for options in ({**OPTIONS, "listen_preserve_audio": True}, {**OPTIONS, "playback_quality_min_percent": 0}):
        steps = run([False] * 6 + [True] * 10, options)
        assert all(np.all(s["pcm"] == 1000) for s in steps)
