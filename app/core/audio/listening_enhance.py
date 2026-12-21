# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Listening-side tone shaping for the live speaker: settings, AGC parameters and the filter chain.

Everything here changes only what the speaker plays. Recordings, the decoder and
the saved audio never pass through it. With every value at its default the
chain returns its input untouched.
"""
import math

import numpy as np

_LFILTER = []


def _lfilter():
    """scipy's lfilter, imported on first use: the live chain runs in C (listening_dsp), so the speaker
    process does not pay scipy.signal's ~0.8 s and tens of MB unless the reference path runs.
    None without scipy (the pure-Python biquad below keeps the speaker alive)."""
    if not _LFILTER:
        try:
            from scipy.signal import lfilter
        except ImportError:   # pragma: no cover - scipy ships with the receiver
            lfilter = None
        _LFILTER.append(lfilter)
    return _LFILTER[0]

# name -> (minimum, maximum, default). Integers, as the settings window sends them.
LISTEN_RANGES = {
    'agc_target_db': (-40, -6, -18),
    'agc_max_boost_db': (0, 30, 21),
    'agc_floor_db': (-70, -20, -40),
    'listen_gain_db': (-12, 24, 0),
    'listen_noise_percent': (0, 100, 0),
    'listen_low_cut_hz': (0, 800, 0),
    'listen_high_cut_hz': (1500, 4000, 4000),
    'listen_clarity_db': (0, 12, 0),
    'listen_compression': (0, 100, 0),
}
AGC_SPEEDS = (('slow', '遅'), ('normal', '標準'), ('fast', '速'))
AGC_RELEASE_SECONDS = {'slow': 1.6, 'normal': .8, 'fast': .4}   # 'normal' is SpeechAgc's own release
DEFAULT_AGC_SPEED = 'normal'
AGC_KEYS = ('agc_target_db', 'agc_max_boost_db', 'agc_floor_db', 'agc_speed')
# The "聞き取りやすくする" group; its 初期値に戻す button clears these.
TONE_KEYS = ('listen_noise_percent', 'listen_low_cut_hz', 'listen_high_cut_hz', 'listen_clarity_db', 'listen_compression')
LISTEN_KEYS = tuple(LISTEN_RANGES) + ('agc_speed',)
CHAIN_KEYS = tuple(name for name in LISTEN_RANGES if name.startswith('listen_'))   # what the speaker chain uses
# A slider that means "off" at its far end instead of at the minimum.
OFF_AT_MAXIMUM = ('listen_high_cut_hz',)


def clean_value(name, raw):
    """A stored number clamped into its range; anything unusable gives the default."""
    low, high, default = LISTEN_RANGES[name]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        return default
    return int(min(high, max(low, round(raw))))


def clean_speed(raw):
    return raw if raw in AGC_RELEASE_SECONDS else DEFAULT_AGC_SPEED


def agc_params(options):
    """Parameters for SpeechAgc.process, or None while none of them was ever set (its built-in values).

    An untouched setting keeps today's behaviour exactly: the AGC was written with
    target 0.12 (-18.4 dBFS), +21 dB at most, 0.01 as the speech floor and 0.8 s release."""
    options = options or {}
    if not any(key in options for key in AGC_KEYS):
        return None
    target = options.get('agc_target_db')
    boost = options.get('agc_max_boost_db')
    floor = options.get('agc_floor_db')
    return dict(
        target=.12 if target is None else 10 ** (clean_value('agc_target_db', target)/20),
        max_gain=11.2 if boost is None else 10 ** (clean_value('agc_max_boost_db', boost)/20),
        floor=.01 if floor is None else 10 ** (clean_value('agc_floor_db', floor)/20),
        release=AGC_RELEASE_SECONDS[clean_speed(options.get('agc_speed'))])


def listen_options(values):
    """The listening values of a settings dict, clamped; only keys that were set."""
    chosen = {name: clean_value(name, values[name]) for name in LISTEN_RANGES if name in values}
    if 'agc_speed' in values:
        chosen['agc_speed'] = clean_speed(values['agc_speed'])
    return chosen


def _biquad(kind, rate, frequency, q, gain_db=0.0):
    """RBJ cookbook coefficients (b, a) with a[0] == 1."""
    w0 = 2*math.pi*frequency/rate
    cosine, alpha = math.cos(w0), math.sin(w0)/(2*q)
    if kind == 'high':
        b = [(1+cosine)/2, -(1+cosine), (1+cosine)/2]
        a = [1+alpha, -2*cosine, 1-alpha]
    elif kind == 'low':
        b = [(1-cosine)/2, 1-cosine, (1-cosine)/2]
        a = [1+alpha, -2*cosine, 1-alpha]
    else:
        amp = 10 ** (gain_db/40)
        b = [1+alpha*amp, -2*cosine, 1-alpha*amp]
        a = [1+alpha/amp, -2*cosine, 1-alpha/amp]
    return np.array(b)/a[0], np.array(a)/a[0]


class _Biquad:
    def __init__(self, kind, rate, frequency, q, gain_db=0.0):
        self.b, self.a = _biquad(kind, rate, frequency, q, gain_db)
        self.state = np.zeros(2)

    def process(self, samples):
        lfilter = _lfilter()
        if lfilter is not None:
            out, self.state = lfilter(self.b, self.a, samples, zi=self.state)
            return out
        b0, b1, b2 = self.b
        a1, a2 = self.a[1], self.a[2]
        z1, z2 = self.state
        out = np.empty(len(samples))
        for i, x in enumerate(samples.tolist()):
            y = b0*x + z1
            z1 = b1*x - a1*y + z2
            z2 = b2*x - a2*y
            out[i] = y
        self.state = np.array([z1, z2])
        return out


class _NoiseReducer:
    """Spectral subtraction as a short causal FIR, so it adds only DELAY samples (1.3 ms).

    Every 10 ms the noise floor of each frequency is tracked as its running minimum
    (rising slowly), a gain per frequency is derived from how far the voice stands
    above it, and that gain becomes a 129-tap filter for the next 10 ms."""
    FRAME = 1024
    TAPS = 129
    DELAY = TAPS//2

    def __init__(self, rate, strength, native=False):
        self._native_enabled = native
        self.hop = rate//100
        self.rate = rate
        self.alpha = 1+2.5*strength/100            # over-subtraction
        self.floor = 10 ** (-(8+16*strength/100)/20)   # deepest cut: -8 .. -24 dB
        self.window = np.hanning(self.FRAME)
        self.taper = np.hanning(self.TAPS+2)[1:-1]
        self.history = np.zeros(self.FRAME)
        self.tail = np.zeros(self.TAPS-1)
        self.noise = None
        self.power = None
        self.gain = None

    def process(self, samples):
        if self._native_enabled and len(samples):
            from core.audio.listening_dsp import noise_process
            output = noise_process(self, samples)
            if output is not None:
                return output
        out = np.empty(len(samples))
        for start in range(0, len(samples), self.hop):
            piece = samples[start:start+self.hop]
            self.history = np.concatenate((self.history[len(piece):], piece))
            out[start:start+len(piece)] = self._filter(piece, self._kernel())
        return out

    def _kernel(self):
        spectrum = np.abs(np.fft.rfft(self.history*self.window)) ** 2
        loud = float(np.sqrt(np.mean(self.history[-self.hop:] ** 2))) > 3.0
        if self.noise is None:
            self.noise, self.power = spectrum.copy(), spectrum.copy()
        elif loud:   # digital silence between calls says nothing about the noise
            self.power = .6*self.power + .4*spectrum
            self.noise = np.minimum(self.power, self.noise*1.004 + 1e-3)
        wanted = np.sqrt(np.maximum(self.floor ** 2, 1 - self.alpha*self.noise/np.maximum(self.power, 1e-9)))
        self.gain = wanted if self.gain is None else .6*self.gain + .4*wanted
        impulse = np.fft.irfft(self.gain, self.FRAME)
        kernel = np.concatenate((impulse[-self.DELAY:], impulse[:self.DELAY+1]))
        return kernel*self.taper

    def _filter(self, piece, kernel):
        joined = np.concatenate((self.tail, piece))
        self.tail = joined[len(piece):] if len(joined) >= self.TAPS-1 else joined
        return np.convolve(joined, kernel, 'valid')[:len(piece)]


class _Compressor:
    """Evens out loud and quiet speech: quiet passages come up, loud ones go down a little."""
    REFERENCE_DB = -26.0
    QUIET_DB = -60.0      # below this nothing is raised (it is noise, not a soft voice)

    def __init__(self, rate, percent):
        self.block = rate//200   # 5 ms
        self.ratio = .7*percent/100
        self.level = self.REFERENCE_DB
        self.gain = 1.0
        self.attack = 1-math.exp(-.005/.010)
        self.release = 1-math.exp(-.005/.200)

    def process(self, samples):
        out = np.empty(len(samples))
        for start in range(0, len(samples), self.block):
            piece = samples[start:start+self.block]
            rms = math.sqrt(float(np.mean(piece*piece)))/32768
            level = 20*math.log10(rms) if rms > 1e-6 else -120.0
            rate = self.attack if level > self.level else self.release
            self.level += rate*(level-self.level)
            raise_db = self.ratio*(self.REFERENCE_DB-self.level)
            raise_db = min(15.0, max(-12.0, raise_db))*min(1.0, max(0.0, (self.level-self.QUIET_DB)/10))
            target = 10 ** (raise_db/20)
            out[start:start+len(piece)] = piece*np.linspace(self.gain, target, len(piece)+1)[1:]
            self.gain = target
        return out


class ListenEnhancer:
    """The speaker-side chain: noise reduction, low/high cut, clarity, compression, gain, limiter."""
    KNEE = .85*32768

    def __init__(self, rate=48000, native=False):
        self.rate = rate
        self._native_enabled = native
        self.settings = None
        self.stages = []
        self.noise = None
        self.compressor = None
        self.gain = 1.0

    def configure(self, values):
        """Apply the listening values of the audio settings; rebuild only what changed."""
        settings = tuple(clean_value(name, (values or {}).get(name, LISTEN_RANGES[name][2])) for name in CHAIN_KEYS)
        if settings == self.settings:
            return
        self.settings = settings
        gain_db, noise, low, high, clarity, compression = settings
        self.gain = 10 ** (gain_db/20)
        self.noise = _NoiseReducer(self.rate, noise, native=self._native_enabled) if noise else None
        self.stages = []
        if low:
            self.stages += [_Biquad('high', self.rate, low, .5412), _Biquad('high', self.rate, low, 1.3066)]
        if high < LISTEN_RANGES['listen_high_cut_hz'][1]:
            self.stages += [_Biquad('low', self.rate, high, .5412), _Biquad('low', self.rate, high, 1.3066)]
        if clarity:
            self.stages.append(_Biquad('peak', self.rate, 2500, .9, clarity))
        self.compressor = _Compressor(self.rate, compression) if compression else None

    @property
    def active(self):
        return bool(self.noise or self.stages or self.compressor or abs(self.gain-1) > 1e-6)

    def reset(self):
        """Forget the stream (the speaker went idle) so the next call starts from silence.
        The noise floor learned so far is kept: a pause inside a call must not make it start over."""
        for stage in self.stages:
            stage.state = np.zeros(2)
        if self.noise:
            self.noise.history[:] = 0
            self.noise.tail[:] = 0
        if self.compressor:
            self.compressor.gain = 1.0
            self.compressor.level = self.compressor.REFERENCE_DB

    def process(self, pcm):
        """int16 mono bytes in, the same number of bytes out."""
        if not self.active or not pcm:
            return pcm
        samples = np.frombuffer(pcm, dtype='<i2').astype(np.float64)
        if self.noise:
            samples = self.noise.process(samples)
        if self._native_enabled:
            from core.audio.listening_dsp import chain_process
            output = chain_process(self, samples)
            if output is not None:
                return output.astype('<i2', copy=False).tobytes()
        for stage in self.stages:
            samples = stage.process(samples)
        if self.compressor:
            samples = self.compressor.process(samples)
        samples = samples*self.gain
        over = np.abs(samples) > self.KNEE
        if over.any():
            room = 32767-self.KNEE
            samples[over] = np.sign(samples[over])*(self.KNEE+room*np.tanh((np.abs(samples[over])-self.KNEE)/room))
        return np.clip(np.rint(samples), -32768, 32767).astype('<i2').tobytes()
