# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from core.audio import listening_dsp as dsp
from core.audio.voice_playback import VoicePlayback


def reference_decay(previous, run, blocks, enabled):
    result = []
    for _ in range(blocks):
        if enabled and previous is not None and run < 6:
            run += 1
            pcm = previous.astype(np.float64) * (.8 ** run)
            pcm[:32] *= np.arange(32) / 32
            pcm[-32:] *= np.arange(31, -1, -1) / 32
            result.append(pcm.astype(np.int16))
        else:
            result.append(np.zeros(160, np.int16))
    return np.concatenate(result) if result else np.zeros(0, np.int16), run


def test_decay_exact_all_pcm_values_and_boundaries():
    assert hasattr(dsp.library(), 'listening_dsp_decay')
    # Cover every signed PCM value, every fade level, both edge ramps.
    values = np.arange(-32768, 32768, dtype=np.int32).astype(np.int16)
    for offset in range(0, len(values), 160):
        previous = np.resize(values[offset:offset+160], 160)
        for run in range(7):
            expected, end = reference_decay(previous, run, 1, True)
            actual, native_end = dsp.decay_blocks(previous, run, 1, True)
            np.testing.assert_array_equal(actual, expected)
            assert native_end == end
    for previous in (None, values[:320:2]):
        for run in (0, 1, 5, 6, 7, 2**63-1):
            for blocks in (0, 1, 4, 8, 48):
                for enabled in (False, True):
                    expected, end = reference_decay(previous, run, blocks, enabled)
                    actual, native_end = dsp.decay_blocks(previous, run, blocks, enabled)
                    np.testing.assert_array_equal(actual, expected)
                    assert native_end == end


def test_voice_policy_exact_and_overflow_atomic():
    for mode in (-100, 0, 1, 2, 3, 4, 7, 100, 2**80, True, False):
        for parity in (False, True):
            for rich in (False, True):
                for run in (0, 1, 2, 3, 20):
                    for in_data in (False, True):
                        controller = SimpleNamespace(data_run=run, in_data=in_data)
                        p = parity
                        if p and mode not in (0, 1, 2, 3) and rich:
                            p = False
                        mask = [mode in (2, 3)]*2 + [mode in (1, 3)]*2 if p else [True]*4
                        if p:
                            run_end = 0 if any(mask) else run+1
                            data_end = False if any(mask) else (in_data or run_end >= 3)
                        else:
                            run_end, data_end = run, in_data
                        assert dsp.voice_policy(controller, mode, parity, rich) == (p, mask)
                        assert (controller.data_run, controller.in_data) == (run_end, data_end)
    controller = SimpleNamespace(data_run=2**63-1, in_data=False)
    assert dsp.voice_policy(controller, 0, True, False) is None
    assert (controller.data_run, controller.in_data) == (2**63-1, False)
    for mode in (3.0, None, '3'):
        assert dsp.voice_policy(controller, mode, True, False) is None
    output = np.full(6, -99, np.int64)
    assert dsp.library().listening_dsp_voice_policy(0, 1, 0, 2**63-1, 0, output.ctypes.data) == -1
    np.testing.assert_array_equal(output, [-99]*6)


def test_invalid_decay_gain_keeps_state_and_output():
    previous = np.ones(160, np.int16)
    for invalid in (np.nan, np.inf, -1., 2.):
        gains = np.array([.8 ** n for n in range(1, 7)])
        gains[-1] = invalid
        run, output = ct.c_int64(2), np.full(160, -99, np.int16)
        assert dsp.library().listening_dsp_decay(previous.ctypes.data, gains.ctypes.data,
            1, True, ct.byref(run), output.ctypes.data) == -1
        assert run.value == 2
        np.testing.assert_array_equal(output, np.full(160, -99, np.int16))


def test_conceal_missing_native_reference_sequence():
    options = dict(pitch_plc=False, crc_concealment=True, speaker_agc=False)
    a, b = VoicePlayback(), VoicePlayback()
    a._engine = b._engine = lambda options: None
    rng = np.random.default_rng(11)
    for initial in (0, 2, 5, 6, 7):
        a.last_good = b.last_good = rng.integers(-32768, 32768, 160, dtype=np.int16)
        a.conceal_run = b.conceal_run = initial
        for frames in (0, 1, 2, 12, -1):
            actual = a.conceal_missing(frames, options)
            with patch.object(dsp, 'decay_blocks', return_value=None):
                expected = b.conceal_missing(frames, options)
            np.testing.assert_array_equal(actual, expected)
            assert a.conceal_run == b.conceal_run


if __name__ == '__main__':
    test_decay_exact_all_pcm_values_and_boundaries()
    test_voice_policy_exact_and_overflow_atomic()
    test_conceal_missing_native_reference_sequence()
    test_invalid_decay_gain_keeps_state_and_output()
    print('decay PCM, data policy, conceal_missing: exact; normal exit')
