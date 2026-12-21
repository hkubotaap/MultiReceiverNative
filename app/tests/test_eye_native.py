# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Numerical/transport compatibility and fallback of the C eye calculator; no RF."""
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from core.rf import eye_pattern as eye
from core.rf import eye_fast
from test_eye_pattern import fsk4, tail, SPS


@pytest.fixture(autouse=True)
def native_backend(monkeypatch):
    monkeypatch.delenv('STD_T98_EYE_BACKEND', raising=False)
    assert eye_fast.available(), eye_fast.load_error()


def assert_same(a, b):
    if a is None:
        assert b is None
        return
    assert b is not None
    assert a['symbols'] == b['symbols']
    for key in ('opening', 'spread', 'offset_hz'):
        assert a[key] == pytest.approx(b[key], rel=1e-10, abs=1e-9)
    np.testing.assert_array_equal(a['image'], b['image'])


@pytest.mark.parametrize('noise', [0., .2, .4, 1.])
@pytest.mark.parametrize('centre', [0., .5, -.8])
@pytest.mark.parametrize('seed', [1, 9])
def test_eye_pixels_and_figures_match_the_reference(noise, centre, seed):
    x = tail(fsk4(noise=noise, centre=centre, seed=seed))
    assert eye.backend() == 'c'
    assert_same(eye.eye_image_python(x, SPS), eye.eye_image(x, SPS))


@pytest.mark.parametrize('sps', [2., 2.5, 4., 8., 16., 62500/2400, 32.5])
def test_interpolation_and_density_match_with_fractional_and_integral_periods(sps):
    rng = np.random.default_rng(4)
    n = int(sps*480)
    signals = [rng.normal(size=n), np.sin(np.arange(n)*.083)+.1*rng.normal(size=n)]
    if sps.is_integer():
        signals.append(np.repeat(rng.choice([-3., -1., 1., 3.], 480), int(sps)))
    for x in signals:
        assert_same(eye.eye_image_python(x, sps), eye.eye_image(x, sps))


@pytest.mark.parametrize('kind', ['empty', 'short', 'zero', 'constant', 'nan', 'inf'])
def test_unrenderable_input_is_ignored(kind):
    x = np.zeros(int(480*SPS))
    if kind == 'empty': x = np.zeros(0)
    if kind == 'short': x = np.zeros(100)
    if kind == 'constant': x[:] = .125
    if kind == 'nan': x[111] = np.nan
    if kind == 'inf': x[111] = np.inf
    assert_same(eye.eye_image_python(x, SPS), eye.eye_image(x, SPS))


@pytest.mark.parametrize('sps', [0., -1., float('nan'), float('inf')])
def test_invalid_period_is_rejected_without_native_undefined_behavior(sps):
    with pytest.raises(ValueError):
        eye.eye_image(np.zeros(2000), sps)


def test_strided_input_is_owned_and_source_is_not_mutated():
    source = tail(fsk4(noise=.2))
    before = source.copy()
    x = source[::-1]
    assert_same(eye.eye_image_python(x, SPS), eye.eye_image(x, SPS))
    np.testing.assert_array_equal(before, source)


def test_parallel_calculations_have_no_shared_scratch_or_image_buffers():
    inputs = [tail(fsk4(noise=n*.03, centre=n*.02)) for n in range(12)]
    expected = [eye.eye_image_python(x, SPS) for x in inputs]
    with ThreadPoolExecutor(max_workers=4) as pool:
        actual = list(pool.map(lambda x: eye.eye_image(x, SPS), inputs))
    for a, b in zip(expected, actual):
        assert_same(a, b)
    assert len({x['image'].ctypes.data for x in actual}) == len(actual)


def test_missing_dll_falls_back_and_python_override_remains_available(monkeypatch, tmp_path):
    x = tail(fsk4(noise=.1))
    expected = eye.eye_image_python(x, SPS)
    monkeypatch.setattr(eye_fast, '_lib', None)
    monkeypatch.setattr(eye_fast, '_error', None)
    monkeypatch.setattr(eye_fast, 'LIBRARY', tmp_path/'missing.dll')
    assert eye.backend() == 'python' and eye_fast.load_error()
    assert_same(expected, eye.eye_image(x, SPS))
    monkeypatch.setenv('STD_T98_EYE_BACKEND', 'python')
    assert eye.backend() == 'python'


def test_changed_calibration_constants_use_the_reference(monkeypatch):
    monkeypatch.setattr(eye, 'GAMMA', 1.)
    assert eye.backend() == 'python'
    x = tail(fsk4())
    assert_same(eye.eye_image_python(x, SPS), eye.eye_image(x, SPS))
