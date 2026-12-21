# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.analysis.codec_quality import apply_listening_gain, matched_listening_gains, matched_listening_pcm


def test_multiple_codec_levels_match_without_mutating_source_pcm():
    loud = np.tile(np.array([-4000, -2000, 2000, 4000], np.int16), 100)
    pcms = [loud, loud // 4, loud // 8]
    source = [pcm.copy() for pcm in pcms]
    adjustment = matched_listening_gains(pcms)
    output = [apply_listening_gain(pcm, gain) for pcm, gain in zip(pcms, adjustment['gains'])]
    np.testing.assert_array_equal(output[0], output[1])
    np.testing.assert_array_equal(output[0], output[2])
    assert adjustment['gains'][2] / adjustment['gains'][0] == pytest.approx(8)
    for a, b in zip(pcms, source):
        np.testing.assert_array_equal(a, b)
    pair, pair_adjustment = matched_listening_pcm(*pcms[:2])
    np.testing.assert_array_equal(pair[0], pair[1])
    assert pair_adjustment['silent_inputs'] == [False, False]


def test_common_peak_headroom_prevents_clipping_and_preserves_silent_input():
    spiky = np.zeros(1000, np.int16)
    spiky[0] = -32768
    voice = np.full(1000, 1000, np.int16)
    silent = np.zeros(1000, np.int16)
    adjustment = matched_listening_gains([spiky, voice, silent])
    output = [apply_listening_gain(pcm, gain) for pcm, gain in zip((spiky, voice, silent), adjustment['gains'])]
    assert all(np.max(np.abs(pcm.astype(np.float64))) <= 32767*.95+1 for pcm in output)
    assert not output[2].any() and adjustment['silent_inputs'] == [False, False, True]
    assert np.sqrt(np.mean(output[0].astype(float)**2)) == pytest.approx(np.sqrt(np.mean(output[1].astype(float)**2)), abs=.5)


@pytest.mark.parametrize('pcms', [[], [np.zeros(0, np.int16)], [np.zeros(3, np.int16), np.zeros(4, np.int16)],
                                  [np.zeros(5, float)], [np.zeros((2, 2), np.int16)]])
def test_invalid_listening_inputs_are_rejected(pcms):
    with pytest.raises(ValueError):
        matched_listening_gains(pcms)


@pytest.mark.parametrize('gain', [float('nan'), float('inf'), -1])
def test_nonfinite_or_negative_gain_is_rejected(gain):
    with pytest.raises(ValueError):
        apply_listening_gain(np.ones(160, np.int16), gain)
