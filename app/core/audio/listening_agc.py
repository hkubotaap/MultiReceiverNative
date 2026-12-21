# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Volume following for listening PCM; no codec changes or extra samples."""
import math

import numpy as np


class ListeningAgc:
    """One recording's gain state, shared across its sequential render chunks.

    Input is mono PCM16. Streaming calls end on a 20 ms boundary; the final
    call may contain a shorter tail. 8/48 kHz renderer chunks already align.
    Gain remains continuous across low-level blocks and chunk boundaries.
    """

    def __init__(self, sample_rate=8000, target_rms=4000.0, peak_limit=30000.0, native=True):
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, (int, np.integer)) or not 1000 <= sample_rate <= 192000:
            raise ValueError("Invalid sample rate")
        if not math.isfinite(target_rms) or not math.isfinite(peak_limit) or not 0 < target_rms < peak_limit <= 32767:
            raise ValueError("Invalid listening level")
        self.sample_rate = int(sample_rate)
        self._native_enabled = native
        self.frame_samples = max(1, round(self.sample_rate*.02))
        self.target_rms = float(target_rms)
        self.peak_limit = float(peak_limit)
        self.gain = 1.0
        self.started = False
        # Speech is judged against the recording's own level, so quiet
        # recordings are raised too; only near-silence is never boosted.
        self.silence_floor = 25.0
        self.relative_floor = 10**(-18/20)
        self.level_power = 0.0
        self.speech_seconds = 0.0
        self.weak_tau = 1.5
        self.max_gain = 32.0
        self.min_gain = .125

    def process(self, pcm):
        source = np.asarray(pcm)
        if source.ndim != 1 or not np.isfinite(source).all():
            raise ValueError("Expected finite mono PCM")
        source = source.astype(np.int16, copy=False)
        if self._native_enabled and len(source):
            from core.audio.listening_dsp import agc_process
            output = agc_process(self, source)
            if output is not None:
                return output
        output = source.copy()
        size = self.frame_samples
        whole = len(source)//size*size
        if whole:
            # Level per 20 ms block in one pass; only the gain state is stepped
            # block by block. Same values as handling one block at a time.
            blocks = source[:whole].reshape(-1, size).astype(np.float64)
            levels = np.sqrt(np.mean(blocks*blocks, axis=1))
            peaks = np.max(np.abs(blocks), axis=1)
            seconds = size/self.sample_rate
            starts, targets, taus = [], [], []
            for rms, peak in zip(levels.tolist(), peaks.tolist()):
                start_log, target_log, tau = self._step(rms, peak, seconds)
                starts.append(start_log); targets.append(target_log); taus.append(tau)
            output[:whole] = self._shape(blocks, np.array(starts)[:, None], np.array(targets)[:, None],
                                         np.array(taus)[:, None]).reshape(-1)
        if whole < len(source):
            block = source[whole:].astype(np.float64)
            rms = float(np.sqrt(np.mean(block*block)))
            peak = float(np.max(np.abs(block)))
            start_log, target_log, tau = self._step(rms, peak, len(block)/self.sample_rate)
            output[whole:] = self._shape(block, start_log, target_log, tau)
        return output

    def _shape(self, block, start_log, target_log, tau):
        times = np.arange(block.shape[-1], dtype=np.float64)/self.sample_rate
        gain = np.exp(target_log+(start_log-target_log)*np.exp(-times/tau))
        adjusted = block*gain
        # Only exceptional peaks reach the soft safety limiter while the
        # fast gain reduction settles; no hard framewise gain discontinuity.
        knee = .9*self.peak_limit
        high = np.abs(adjusted) > knee
        adjusted[high] = np.sign(adjusted[high])*(knee+(self.peak_limit-knee)*np.tanh(
            (np.abs(adjusted[high])-knee)/(self.peak_limit-knee)))
        return np.clip(np.rint(adjusted), -self.peak_limit, self.peak_limit).astype(np.int16)

    def _step(self, rms, peak, seconds):
        """Advance the gain state over one block; returns its gain-curve parameters."""
        floor = max(self.silence_floor, self.relative_floor*math.sqrt(self.level_power)) if self.started else self.silence_floor
        if rms >= floor:
            if not self.started:
                self.level_power = rms*rms
                self.started = True
            self.speech_seconds += seconds
            # Fast while the first words set the level, then slow enough
            # to keep syllables and words in their natural proportion.
            level_tau = .1+.5*min(1.0, self.speech_seconds/2.0)
            blend = 1-math.exp(-seconds/level_tau)
            self.level_power += blend*(rms*rms-self.level_power)
            level = math.sqrt(self.level_power)
            wanted = min(self.max_gain, max(self.min_gain, self.target_rms/level))
            tau = .08 if wanted < self.gain else .18
        elif self.started and rms >= self.silence_floor:
            # Pauses keep nearly the current gain, so the next word starts
            # at the same level. A long weaker passage (another talker, or
            # a loud click that set the first level) is reached slowly.
            blend = 1-math.exp(-seconds/self.weak_tau)
            self.level_power += blend*(rms*rms-self.level_power)
            wanted = min(self.max_gain, max(self.min_gain, self.target_rms/math.sqrt(self.level_power)))
            tau = .30
        else:
            wanted = self.gain
            tau = .30
        # Peak protection also slews, rather than jumping at a 20 ms edge.
        if peak and self.gain*peak > .9*self.peak_limit:
            wanted = min(wanted, .9*self.peak_limit/peak)
            tau = .001
        start_log = math.log(self.gain)
        target_log = math.log(max(wanted, 1e-9))
        self.gain = math.exp(target_log+(start_log-target_log)*math.exp(-seconds/tau))
        return start_log, target_log, tau


def adjust_listening_volume(pcm, sample_rate=8000):
    """A fresh recording starts from its first audible block, not another call."""
    return ListeningAgc(sample_rate).process(pcm)
