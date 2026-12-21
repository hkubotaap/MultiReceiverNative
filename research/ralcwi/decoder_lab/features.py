# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Explicit bit hypotheses and source-reference features, outside synthesis."""
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import gaussian_filter1d


ENVELOPE_HZ = np.linspace(125., 3875., 32)


def read_reference_audio(path):
    rate, samples = wavfile.read(Path(path))
    if samples.ndim != 1:
        raise ValueError("Reference audio must be mono; select/calibrate microphone channels explicitly")
    if np.issubdtype(samples.dtype, np.integer):
        info = np.iinfo(samples.dtype)
        if samples.dtype == np.uint8:
            samples = (samples.astype(float) - 128) / 128
        else:
            samples = samples.astype(float) / max(abs(info.min), info.max)
    else:
        samples = samples.astype(float)
    if rate < 8000 or not np.isfinite(samples).all():
        raise ValueError("Expected finite mono reference sampled at least8kHz")
    return int(rate), samples


def reference_features(samples, rate, center_seconds):
    """40-ms source window; relative 100-Hz-smoothed log-power envelope."""
    count = round(.04 * rate)
    start = round(center_seconds * rate) - count // 2
    if start < 0 or start + count > len(samples):
        raise ValueError("Reference window extends outside measured audio")
    x = np.asarray(samples[start:start + count], float)
    rms = float(np.sqrt(np.mean(x*x)))
    window = np.hanning(len(x))
    fft_length = 1 << max(11, (len(x)-1).bit_length())
    power = np.abs(np.fft.rfft(x * window, n=fft_length)) ** 2
    power = gaussian_filter1d(power, 100 * fft_length / rate, mode="nearest")
    db = 10*np.log10(np.maximum(power, 1e-20))
    envelope = np.interp(ENVELOPE_HZ, np.fft.rfftfreq(fft_length, 1/rate), db)
    envelope -= envelope.mean()
    pitch, confidence = autocorrelation_pitch(x, rate)
    return {"rms_dbfs": float(20*np.log10(max(rms, 1e-12))), "envelope_db": envelope,
            "estimated_f0_hz": pitch, "f0_periodicity": confidence}


def autocorrelation_pitch(samples, rate, minimum_hz=65., maximum_hz=400.):
    """Replaceable reference-label estimator, not a RALCWI voicing decoder."""
    from scipy.signal import find_peaks, correlate
    x = np.asarray(samples, float)
    x = x - x.mean()
    if np.sqrt(np.mean(x*x)) < 1e-5:
        return np.nan, 0.
    values = correlate(x, x, mode="full", method="fft")[len(x)-1:]
    energy = np.r_[0., np.cumsum(x*x)]
    lags = np.arange(len(x))
    denominator = np.sqrt(np.maximum(energy[len(x)-lags] * (energy[-1]-energy[lags]), 1e-30))
    normalized = values/denominator
    lower, upper = int(rate/maximum_hz), min(int(rate/minimum_hz), len(x)//2)
    peaks, _ = find_peaks(normalized[lower:upper+1])
    if not len(peaks):
        return np.nan, 0.
    peaks += lower
    best_score = float(normalized[peaks].max())
    # Prefer the earliest almost-equal periodic peak over integer multiples.
    lag = int(peaks[np.flatnonzero(normalized[peaks] >= best_score-.02)[0]])
    confidence = float(np.clip(normalized[lag], 0, 1))
    if confidence < .6:
        return np.nan, confidence
    a, b, c = normalized[lag-1:lag+2]
    shift = .5*(a-c)/(a-2*b+c) if abs(a-2*b+c) > 1e-12 else 0.
    return float(rate/(lag+np.clip(shift, -.5, .5))), confidence


def candidate_features(frames, layout):
    bits = np.unpackbits(frames.payloads, axis=1)
    pitch = sum(bits[:, group["chronological_positions"]] * group["weight"] for group in layout["pitch_groups"])
    # Opaque bit word: this is a key, not a chosen numerical gain weighting.
    level_bits = np.stack([bits[:, group["chronological_positions"]] for group in layout["level_groups"]], axis=-1)
    level = np.sum(level_bits * (1 << np.arange(level_bits.shape[-1]-1, -1, -1)), axis=-1)
    spectral = np.stack([bits[:, group] for group in layout["spectral_groups"]], axis=-1)
    context = np.repeat(bits[:, layout["uncovered_positions"]], 4, axis=0)
    return {"pitch_codes": pitch.astype(int), "level_words": level.astype(int),
            "spectral_bits": spectral.reshape(-1, spectral.shape[-1]).astype(int),
            "packet_uncovered_context": context.astype(float)}


def spectral_stage_codes(spectral_bits, groups):
    bits = np.asarray(spectral_bits)
    used = [i for group in groups for i in group]
    if (bits.ndim != 2 or not np.isin(bits, [0, 1]).all() or not groups or not used
            or len(set(used)) != len(used) or any(not group for group in groups)
            or min(used) < 0 or max(used) >= bits.shape[1]):
        raise ValueError("Invalid explicit spectral grouping hypothesis")
    return np.stack([np.sum(bits[:, group] * (1 << np.arange(len(group)-1, -1, -1)), axis=1)
                     for group in groups], axis=1).astype(int)


def pitch_metrics(predicted_hz, target_hz):
    p, t = np.asarray(predicted_hz, float), np.asarray(target_hz, float)
    if p.shape != t.shape:
        raise ValueError("Pitch evaluation shapes differ")
    valid = np.isfinite(p) & np.isfinite(t) & (p > 0) & (t > 0)
    if not valid.any():
        return {"rows": len(p), "evaluated": 0, "coverage": 0., "mae_hz": None, "mae_cents": None, "p95_absolute_cents": None}
    error = np.abs(1200*np.log2(p[valid]/t[valid]))
    return {"rows": len(p), "evaluated": int(valid.sum()), "coverage": float(valid.mean()),
            "mae_hz": float(np.mean(np.abs(p[valid]-t[valid]))), "mae_cents": float(error.mean()),
            "p95_absolute_cents": float(np.quantile(error, .95))}


def envelope_metrics(predicted_db, target_db):
    p, t = np.asarray(predicted_db, float), np.asarray(target_db, float)
    if p.ndim != 2 or p.shape != t.shape:
        raise ValueError("Envelope evaluation shapes differ")
    valid = np.isfinite(p).all(axis=1) & np.isfinite(t).all(axis=1)
    distance = np.sqrt(np.mean((p[valid]-t[valid])**2, axis=1))
    return {"rows": len(p), "evaluated": int(valid.sum()), "coverage": float(valid.mean()) if len(p) else 0.,
            "mean_lsd_db": float(distance.mean()) if len(distance) else None,
            "p95_lsd_db": float(np.quantile(distance, .95)) if len(distance) else None,
            "definition": "RMS dB difference on32 bins125..3875Hz after per-window mean removal"}
