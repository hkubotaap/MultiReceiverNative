# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""AMBE+2 3600x2450 reference encoder; see ../ENCODER.md for design choices.

The wire layout, codebooks and predictor invert AMBE2_DECODER_SPEC.md v0.13.
PCM analysis is a separately identified reference policy, not a DVSI algorithm.
Input is 160 real samples in PCM16 *units*, at 8000 Hz (floats are not normalized).
"""
from dataclasses import dataclass, field
import math

import numpy as np

from . import _tables as T
from .bitio import (InputInvalid, b_to_u, c_to_code72, c_to_dibit36, encode_u,
                    info49_to_t49, u_to_info49)
from .decoder import (FORMATS, MAXL, N, PITCH_F, PITCH_L, _harm, reconstruct,
                      tone_kind, voicing_m500)

ENCODER_PROFILE_ID = "HR-PUBLIC-ENCODER-v1"
ANALYSIS_ID = "CAUSAL320-ACF-HANN-BANDPOWER-v1"
_F = np.asarray(PITCH_F)
_GAIN = np.asarray(T.GAIN)
_PRBA24 = np.asarray(T.PRBA24)
_PRBA58 = np.asarray(T.PRBA58)
_HOC = [np.asarray(rows) for rows in T.HOC]
_WINDOW = np.hanning(320)
_TIME = np.arange(320)
_FFT_SIZE = 1024
_FFT_F = np.fft.rfftfreq(_FFT_SIZE)


@dataclass
class EncoderState:
    last_gamma: float = 0.0
    last_L: int = 15
    last_lambda: np.ndarray = field(default_factory=lambda: _harm(np.ones(15), 15))
    history: np.ndarray = field(default_factory=lambda: np.zeros(N))
    last_pitch: int = 60
    frame_index: int = 0


@dataclass
class EncodedFrame:
    data: bytes
    meta: dict


def _real_array(value, size, name):
    try:
        a = np.asarray(value)
        if a.shape != (size,) or a.dtype.kind not in "iuf":
            raise InputInvalid(f"{name} must contain {size} real samples")
        a = a.astype(float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputInvalid(f"{name} must contain {size} real samples") from exc
    if not np.isfinite(a).all():
        raise InputInvalid(f"{name} must be finite")
    return a


def _integer(value, lo, hi, name):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) \
            or not lo <= value <= hi:
        raise InputInvalid(f"{name} must be an integer in {lo}..{hi}")
    return int(value)


def _format_check(format):
    if format not in FORMATS:
        raise InputInvalid(f"unknown output format {format!r}")


def _pack(u, format):
    if format == "INFO49":
        return u_to_info49(u)
    if format == "T49":
        return info49_to_t49(u_to_info49(u))
    c = encode_u(u)
    return c_to_code72(c) if format == "CODE72" else c_to_dibit36(c)


def _dct(values):
    """Forward transform matching spec §7: C[k] = sum_j c[j] cos(...)/J."""
    J = len(values)
    basis = np.cos(np.pi * np.outer(np.arange(J), np.arange(J) + 0.5) / J)
    return basis @ values / J


def _nearest(rows, target):
    # np.argmin chooses the lowest index in a tie (including duplicate codewords).
    return int(np.argmin(np.sum((rows - target) ** 2, axis=1)))


def quantize_spectrum(lam, L, state):
    """Inverse §7.1..7.3: log magnitudes -> b2..b8, with closed-loop prediction."""
    gamma = float(lam.mean() + 0.5 * math.log2(L))
    b2 = int(np.argmin((_GAIN - (gamma - 0.5 * state.last_gamma)) ** 2))
    # Same lastVoice interpolation and endpoint extension as spec §7.3.
    x = (state.last_L / L) * np.arange(1, L + 1)
    prev = state.last_lambda[1:state.last_L + 1]
    P = np.interp(x, np.arange(1, state.last_L + 1), prev)
    residual = lam - lam.mean() - 0.65 * (P - P.mean())
    R, hoc, start = [], [], 0
    for blk, J in enumerate(T.BLOCKS[L - 9]):
        C = _dct(residual[start:start + J])
        start += J
        R.extend((C[0] + math.sqrt(2) * C[1], C[0] - math.sqrt(2) * C[1]))
        count = min(J - 2, 4)
        hoc.append(_nearest(_HOC[blk][:, :count], C[2:2 + count]) if count else 0)
    G = _dct(np.asarray(R))
    return [b2, _nearest(_PRBA24, G[1:4]), _nearest(_PRBA58, G[4:8]), *hoc]


def _pitch(signal, fallback):
    """Normalized ACF; shortest strong local peak avoids period multiples."""
    corr = np.zeros(125)
    for lag in range(19, 125):
        a, b = signal[lag:], signal[:-lag]
        den = math.sqrt(float(a @ a) * float(b @ b))
        corr[lag] = float(a @ b) / den if den else 0.0
    peaks = [lag for lag in range(20, 124)
             if corr[lag] >= corr[lag - 1] and corr[lag] >= corr[lag + 1]]
    if not peaks:
        return fallback, 0.0
    best = max(corr[lag] for lag in peaks)
    if best < 0.35:
        return fallback, float(best)
    lag = next(lag for lag in peaks if corr[lag] >= best - 0.03)
    den = corr[lag - 1] - 2 * corr[lag] + corr[lag + 1]
    delta = 0.5 * (corr[lag - 1] - corr[lag + 1]) / den if den else 0.0
    f = 1 / (lag + float(np.clip(delta, -0.5, 0.5)))
    index = int(np.argmin(np.abs(np.log(_F / f))))
    return index, float(corr[lag])


def analyze_pcm(pcm, state):
    """Causal 40 ms analysis, no lookahead; independent reference policy."""
    signal = np.concatenate((state.history, pcm))
    signal -= signal.mean()
    b0, periodicity = _pitch(signal, state.last_pitch)
    f, L = PITCH_F[b0], PITCH_L[b0]
    windowed = signal * _WINDOW
    power = np.abs(np.fft.rfft(windowed, _FFT_SIZE)) ** 2
    normalizer = _FFT_SIZE * float(_WINDOW @ _WINDOW)
    magnitudes, confidence = [], []
    for l in range(1, L + 1):
        band = (_FFT_F >= (l - 0.5) * f) & (_FFT_F < (l + 0.5) * f)
        magnitude = math.sqrt(float(power[band].sum()) / normalizer)
        phase = 2 * np.pi * l * f * _TIME
        fit = abs(np.dot(windowed, np.exp(-1j * phase))) / _WINDOW.sum()
        ratio = min(1.0, (fit / max(magnitude, 1e-6)) ** 2)
        # Coherent energy must dominate the harmonic band; noise alone is UV.
        confidence.append(float(ratio >= 0.6) if periodicity >= 0.35 else 0.0)
        magnitudes.append(max(magnitude, 1e-6))
    return b0, np.asarray(magnitudes), np.asarray(confidence), periodicity


class Encoder:
    """Stateful 8 kHz PCM16 -> 20 ms AMBE+2 frames.

    encode_model() also accepts already analyzed MBE parameters. Its magnitudes
    are the decoder's unenhanced M, not E; voicing can be binary or in [0, 1].
    encode_tone() generates explicit tone frames without acoustic tone detection.
    """

    def __init__(self):
        self._state = EncoderState()

    @property
    def state(self):
        """Independent diagnostic snapshot; callers cannot mutate the predictor."""
        s = self._state
        return EncoderState(s.last_gamma, s.last_L, s.last_lambda.copy(),
                            s.history.copy(), s.last_pitch, s.frame_index)

    def reset(self):
        self._state = EncoderState()

    def _result(self, u, format, kind, **meta):
        return EncodedFrame(_pack(u, format), {
            "profile": ENCODER_PROFILE_ID, "format": format, "type": kind,
            "frame_index": self._state.frame_index, "u": list(u), **meta})

    def encode_model(self, pitch_index, magnitudes, voiced=None, format="DIBIT36"):
        """Quantize an MBE model. pitch_index=None explicitly selects SILENCE (L=14).

        For VOICE, M and voiced must have PITCH_L[pitch_index] elements.
        SILENCE uses fixed f=1/32, all UV, and holds the lastVoice predictor.
        Invalid input leaves all encoder state unchanged.
        """
        _format_check(format)
        silence = pitch_index is None
        b0 = 124 if silence else _integer(pitch_index, 0, 119, "pitch_index")
        f, L = (1 / 32, 14) if silence else (PITCH_F[b0], PITCH_L[b0])
        M = _real_array(magnitudes, L, "magnitudes")
        if np.any(M <= 0) or np.any(M > 32768):
            raise InputInvalid("magnitudes must be positive and <= 32768 PCM units")
        if silence:
            if voiced is not None:
                raise InputInvalid("SILENCE has fixed all-unvoiced decisions")
            b1, v = 16, np.zeros(L)
        else:
            requested = _real_array(voiced, L, "voiced")
            if np.any((requested < 0) | (requested > 1)):
                raise InputInvalid("voiced values must be in [0, 1]")
            candidates = np.array([voicing_m500(b0, k, L) for k in range(17)])
            weights = (M / M.max()) ** 2
            b1 = int(np.argmin(np.sum(weights * (candidates - requested) ** 2, axis=1)))
            v = candidates[b1]
        uv_scale = 0.2046 / math.sqrt(2 * math.pi * f)
        lam = (np.log(M) - np.where(v == 1, 0.0, math.log(uv_scale))) / 0.693
        b = [b0, b1, *quantize_spectrum(lam, L, self._state)]
        kind = "SILENCE" if silence else "VOICE"
        _, _, _, gamma, decoded_lam, _ = reconstruct(b, kind, self._state)
        result = self._result(b_to_u(b), format, kind, b=b, pitch_hz=8000 * f,
                              L=L, gamma=gamma,
                              log_spectral_mse=float(np.mean((lam - decoded_lam) ** 2)))
        if not silence:
            self._state.last_gamma = gamma
            self._state.last_L = L
            self._state.last_lambda = _harm(decoded_lam, L)
            self._state.last_pitch = b0
        self._state.frame_index += 1
        return result

    def encode_tone(self, tone_id, amplitude, format="DIBIT36"):
        """Spec §11: tone ID and AD (0..127), four identical ID copies, zero padding."""
        _format_check(format)
        tone_id = _integer(tone_id, 0, 255, "tone_id")
        amplitude = _integer(amplitude, 0, 127, "amplitude")
        kind = tone_kind(tone_id)
        if kind == "INVALID_TONE_ID":
            raise InputInvalid("tone_id must be 5..122, 128..163 or 255")
        u = [0xFC0 | (amplitude >> 1), (tone_id << 4) | (tone_id >> 4),
             ((tone_id & 15) << 7) | (tone_id >> 1),
             ((tone_id & 1) << 13) | (tone_id << 5) | ((amplitude & 1) << 4)]
        result = self._result(u, format, kind, tone_id=tone_id, AD=amplitude)
        self._state.history = np.zeros(N)
        self._state.frame_index += 1
        return result

    def encode(self, pcm, format="DIBIT36"):
        """Encode exactly 160 finite PCM16-unit samples (no automatic scaling).

        Digital silence (RMS < 0.5) uses ID255 ZERO_TONE, which emits exact zero
        rather than SILENCE's comfort spectrum. No automatic tone detection.
        """
        _format_check(format)
        pcm = _real_array(pcm, N, "pcm")
        if np.any((pcm < -32768) | (pcm > 32767)):
            raise InputInvalid("pcm must be in signed PCM16 units (-32768..32767)")
        rms = math.sqrt(float(pcm @ pcm) / N)
        if rms < 0.5:
            result = self.encode_tone(255, 0, format)
            result.meta.update(analysis=ANALYSIS_ID, rms=rms, periodicity=0.0)
        else:
            b0, M, v, periodicity = analyze_pcm(pcm, self._state)
            result = self.encode_model(b0, M, v, format)
            result.meta.update(analysis=ANALYSIS_ID, rms=rms, periodicity=periodicity)
        self._state.history = pcm.copy()
        return result
