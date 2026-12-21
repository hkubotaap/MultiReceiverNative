# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Level-controlled listening and diagnostic metrics, without quality scores."""
import math

import numpy as np


def matched_listening_gains(pcms, target_dbfs=-23.0, peak_fraction=.95):
    """Fixed per-codec RMS gains with one common target and enough peak headroom."""
    arrays = [np.asarray(pcm) for pcm in pcms]
    if not arrays:
        raise ValueError("試聴する音声を指定してください。")
    if any(pcm.dtype != np.int16 or pcm.ndim != 1 for pcm in arrays):
        raise ValueError("試聴音声は1次元のPCM16で指定してください。")
    if not len(arrays[0]) or any(len(pcm) != len(arrays[0]) for pcm in arrays):
        raise ValueError("同じ長さの空でない音声を選んでください。")
    if not math.isfinite(target_dbfs) or not -120 <= target_dbfs <= 0 or not 0 < peak_fraction <= 1:
        raise ValueError("音量一致の目標値が不正です。")
    rms, peak = [], []
    for pcm in arrays:
        floating = pcm.astype(np.float64)
        rms.append(float(np.sqrt(np.mean(floating * floating))))
        peak.append(float(np.max(np.abs(floating))))
    target = min([32768 * 10 ** (target_dbfs / 20)] +
                 [level * 32767 * peak_fraction / maximum for level, maximum in zip(rms, peak) if maximum])
    gains = [target / level if level else 1.0 for level in rms]
    return {"gains": gains, "source_rms": rms, "target_rms": target,
            "target_dbfs": target_dbfs, "peak_fraction": peak_fraction,
            "silent_inputs": [level == 0 for level in rms],
            "method": "区間RMSを固定倍率で一致、共通の最大値制限。AGC・フィルタなし。"}


def apply_listening_gain(pcm, gain):
    samples = np.asarray(pcm)
    if samples.ndim != 1 or samples.dtype != np.int16 or not math.isfinite(gain) or gain < 0:
        raise ValueError("試聴用のPCM16と有限な倍率が必要です。")
    return np.clip(np.rint(samples.astype(np.float64) * gain), -32768, 32767).astype(np.int16)


def matched_listening_pcm(a, b, target_dbfs=-23.0, peak_fraction=.95):
    """Match a pair's whole-excerpt RMS. Silent inputs stay silent."""
    adjustment = matched_listening_gains((a, b), target_dbfs, peak_fraction)
    return [apply_listening_gain(pcm, gain) for pcm, gain in zip((a, b), adjustment["gains"])], adjustment


def waveform_diagnostics(pcm, rate=8000):
    """Frame-join steps and crest factor; these do not rank perceived quality."""
    samples = np.asarray(pcm, dtype=np.float64)
    if not len(samples):
        return {"crest_db": None, "join_step_rms": 0.0, "adjacent_step_rms": 0.0}
    rms = float(np.sqrt(np.mean(samples * samples)))
    peak = float(np.max(np.abs(samples)))
    diff = np.diff(samples)
    joins = diff[159::160]
    return {"crest_db": 20 * math.log10(peak / rms) if rms and peak else None,
            "join_step_rms": float(np.sqrt(np.mean(joins * joins))) if len(joins) else 0.0,
            "adjacent_step_rms": float(np.sqrt(np.mean(diff * diff))) if len(diff) else 0.0,
            "rate": rate, "note": "診断値。小さい境界段差・特定のcrest値が高音質を保証するものではない。"}
