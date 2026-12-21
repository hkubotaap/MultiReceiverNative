# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest
from core.audio import listening_dsp
from core.audio.plc import PitchConcealer


def same(a, b):
    np.testing.assert_array_equal(a.history, b.history)
    assert (a.lost, a.position, a.periods, a.period) == (b.lost, b.position, b.periods, b.period)


@pytest.mark.parametrize("seed", range(5))
def test_history_and_recovery_exact(seed):
    assert hasattr(listening_dsp.library(), "listening_dsp_pitch_push")
    rng = np.random.default_rng(seed)
    a, b = PitchConcealer(), PitchConcealer(native=False)
    for i in range(180):
        if i % 3:
            n = int(rng.choice([0, 1, 39, 40, 41, 160, 579, 580, 581, 1200]))
            source = rng.normal(0, 8000, n * 2)[::2]
            saved = source.copy()
            x, y = a.push(source), b.push(source)
            np.testing.assert_array_equal(x, y)
            np.testing.assert_array_equal(source, saved)
            if len(source):
                assert np.shares_memory(x, source) == np.shares_memory(y, source)
        else:
            n = int(rng.choice([0, 1, 79, 80, 160, 320, 960, 1280]))
            np.testing.assert_array_equal(a.conceal(n), b.conceal(n))
        same(a, b)
        if i % 31 == 30:
            a.reset(); b.reset(); same(a, b)


def test_old_dll_fallback(monkeypatch):
    monkeypatch.setattr(listening_dsp, "library", lambda: None)
    a, b = PitchConcealer(), PitchConcealer(native=False)
    speech = np.sin(np.arange(800) / 13) * 8000
    a.push(speech); b.push(speech)
    np.testing.assert_array_equal(a.conceal(160), b.conceal(160))
    np.testing.assert_array_equal(a.push(speech[:17]), b.push(speech[:17]))
    same(a, b)
