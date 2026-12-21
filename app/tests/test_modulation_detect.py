# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.rf.modulation_detect import FSK4, IDLE, PI4QPSK, ModulationTracker, classify

FS = 48_000
BAUD = 2400
SPS = FS // BAUD
rng = np.random.default_rng(7)


def _rrc(alpha=0.35, span=8):
    t = (np.arange(-span * SPS, span * SPS + 1)) / SPS
    with np.errstate(divide="ignore", invalid="ignore"):
        h = (np.sin(np.pi * t * (1 - alpha)) + 4 * alpha * t * np.cos(np.pi * t * (1 + alpha))) / (
            np.pi * t * (1 - (4 * alpha * t) ** 2))
    h[t == 0] = 1 - alpha + 4 * alpha / np.pi
    edge = np.isclose(np.abs(4 * alpha * t), 1)
    h[edge] = alpha / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * alpha)) + (1 - 2 / np.pi) * np.cos(np.pi / (4 * alpha)))
    return h / np.sqrt(np.sum(h ** 2))


def fsk4(symbols=600):
    levels = rng.choice([-3, -1, 1, 3], symbols)
    freq = np.repeat(levels * 800.0 / 3, SPS)     # +-800 Hz
    return np.exp(2j * np.pi * np.cumsum(freq) / FS).astype(np.complex64)


def pi4qpsk(symbols=600):
    steps = rng.choice([1, 3, 5, 7], symbols) * np.pi / 4
    phase = np.cumsum(steps)
    up = np.zeros(symbols * SPS, np.complex64)
    up[::SPS] = np.exp(1j * phase)
    return np.convolve(up, _rrc(), mode="same").astype(np.complex64)


def noisy(x, snr_db):
    power = np.mean(np.abs(x) ** 2)
    sigma = np.sqrt(power / 10 ** (snr_db / 10) / 2)
    return (x + sigma * (rng.standard_normal(x.size) + 1j * rng.standard_normal(x.size))).astype(np.complex64), sigma ** 2 * 2


@pytest.mark.parametrize("snr", [15, 25, 40])
def test_fsk_and_qpsk_are_told_apart(snr):
    x, noise = noisy(fsk4(), snr)
    assert classify(x, noise)[0] == FSK4
    x, noise = noisy(pi4qpsk(), snr)
    assert classify(x, noise)[0] == PI4QPSK


def test_noise_and_short_blocks_are_idle():
    noise = (rng.standard_normal(20000) + 1j * rng.standard_normal(20000)).astype(np.complex64)
    assert classify(noise, 2.0)[0] == IDLE
    assert classify(fsk4()[:100], 1e-3)[0] == IDLE


def test_tracker_votes_and_resets():
    tracker = ModulationTracker(2)
    x, noise = noisy(fsk4(), 30)
    assert [tracker.update(0, x, noise) for _ in range(3)] == [FSK4] * 3
    assert tracker.update(0, np.zeros(1000, np.complex64), noise) == IDLE
    assert tracker.update(1, noisy(pi4qpsk(), 30)[0], noise) == PI4QPSK
