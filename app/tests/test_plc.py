# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np

from core.audio import plc
from core.audio.plc import PitchConcealer, estimate_pitch


def voiced(seconds, period=80, amplitude=8000):
    n = np.arange(int(8000 * seconds))
    return amplitude * (np.sin(2*np.pi*n/period) + 0.4*np.sin(4*np.pi*n/period))


def test_estimates_the_pitch_period():
    assert estimate_pitch(voiced(0.1, 57)) in (57, 114)
    assert estimate_pitch(voiced(0.1, 100)) == 100


def test_fill_continues_the_waveform_then_fades_to_silence():
    speech = voiced(0.2)
    concealer = PitchConcealer()
    concealer.push(speech[:800])
    fill = concealer.conceal(1280)
    # Phase-continuous: the filler is the signal that would have followed.
    assert np.allclose(fill[:plc.HOLD_SAMPLES], speech[800:800+plc.HOLD_SAMPLES], atol=1)
    assert not np.any(fill[plc.HOLD_SAMPLES + plc.FADE_SAMPLES:])
    # No per-20 ms dips while held at full level.
    envelope = [np.abs(fill[i:i+40]).max() for i in range(0, plc.HOLD_SAMPLES, 40)]
    assert min(envelope) > 0.9 * max(envelope)


def test_resumed_speech_is_cross_faded_and_short_history_is_silent():
    concealer = PitchConcealer()
    assert not np.any(concealer.conceal(160))  # nothing to repeat yet
    speech = voiced(0.2)
    concealer.push(speech[:800])
    concealer.conceal(160)
    resumed = concealer.push(-speech[960:1120])  # opposite phase: a click without cross-fade
    assert abs(resumed[0] - speech[960]) < abs(resumed[0] + speech[960])
    assert np.allclose(resumed[plc.RECOVERY_SAMPLES:], -speech[960+plc.RECOVERY_SAMPLES:1120])
