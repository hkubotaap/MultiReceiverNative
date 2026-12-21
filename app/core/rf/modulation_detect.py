# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Tell 4値FSK (STD-T102) from π/4シフトQPSK (STD-T61) on one 6.25 kHz channel.

タクシー無線 puts both systems on the same four bands and the same raster, so a
channel's modulation cannot come from the band plan. A 4FSK carrier is constant
envelope; a band-limited π/4-QPSK carrier is not (its envelope dips at the
symbol transitions). The envelope's coefficient of variation separates them
without knowing the symbol rate, which the published tables do not give.
Noise alone has a Rayleigh envelope (CV ~0.52), so a channel must first stand
out of the noise floor.
"""
import numpy as np

IDLE, FSK4, PI4QPSK = "idle", "4fsk", "pi4qpsk"
MIN_SNR_DB = 12.0       # below this the envelope statistics are mostly noise
FSK_MAX_CV = 0.17
QPSK_MIN_CV = 0.24
MIN_SAMPLES = 512


def envelope_cv(iq) -> float:
    """Standard deviation over mean of |iq| (0 for a constant envelope)."""
    magnitude = np.abs(np.asarray(iq, dtype=np.complex64))
    mean = float(magnitude.mean()) if magnitude.size else 0.0
    return float(magnitude.std() / mean) if mean > 0 else 0.0


def classify(iq, noise_power) -> tuple[str, float]:
    """(modulation, envelope CV) of ``iq``: one channel's samples, ``noise_power`` its |x|^2 noise floor.

    Returns IDLE when the channel is too short or too weak to judge; a CV
    between the two limits is reported as 4FSK-or-QPSK uncertain via IDLE too,
    so callers only act on a confident answer.
    """
    iq = np.asarray(iq, dtype=np.complex64)
    if iq.size < MIN_SAMPLES or noise_power <= 0:
        return IDLE, 0.0
    power = float(np.mean(np.abs(iq) ** 2))
    cv = envelope_cv(iq)
    if power < noise_power * 10 ** (MIN_SNR_DB / 10):
        return IDLE, cv
    if cv <= FSK_MAX_CV:
        return FSK4, cv
    if cv >= QPSK_MIN_CV:
        return PI4QPSK, cv
    return IDLE, cv


class ModulationTracker:
    """Per channel vote over the last few blocks so one odd block does not flip the label."""

    def __init__(self, channels, history=5):
        self.history = int(history)
        self._votes = [[] for _ in range(int(channels))]

    def update(self, index, iq, noise_power) -> str:
        label, _ = classify(iq, noise_power)
        votes = self._votes[index]
        if label == IDLE:
            votes.clear()      # carrier gone or unclear: start over for the next call
            return IDLE
        votes.append(label)
        del votes[:-self.history]
        return max(set(votes), key=votes.count)
