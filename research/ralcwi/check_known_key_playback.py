# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare playback of the six labelled DJ-DP10 bench captures with their input WAV."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
from core.audio.ralcwi_receiver import render_recording

BENCH = ROOT / "diagnostics" / "ralcwi_privacy_20261118"


def peak_summary(samples, rate):
    """Measure the strongest 80–1000 Hz component in active 100 ms windows."""
    samples = np.asarray(samples, dtype=float)
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    size = round(rate * 0.1)
    windows = samples[:len(samples) // size * size].reshape(-1, size)
    rms = np.sqrt(np.mean(windows ** 2, axis=1))
    active = windows[rms > 0.1 * rms.max(initial=0)]
    if not len(active):
        raise ValueError("No active 100 ms windows")
    tapered = (active - active.mean(axis=1, keepdims=True)) * np.hanning(size)
    spectrum = np.abs(np.fft.rfft(tapered))
    freq = np.fft.rfftfreq(size, 1 / rate)
    band = (freq >= 80) & (freq <= 1000)
    peaks = freq[band][spectrum[:, band].argmax(axis=1)]
    return peaks


def main():
    for key in (1, 2):
        manifest = json.loads((BENCH / f"stimulus_200hz_key{key:05}.json").read_text(encoding="utf-8"))
        stimulus = ROOT / manifest["stimulus"]
        if hashlib.sha256(stimulus.read_bytes()).hexdigest() != manifest["sha256"]:
            raise ValueError(f"Stimulus hash mismatch in key {key} manifest")
        rate, samples = wavfile.read(stimulus)
        reference = np.median(peak_summary(samples, rate))
        print(f"Key {key:05} | stimulus median peak {reference:.0f} Hz")
        for run in manifest["runs"]:
            raw = ROOT / run["raw"]
            pcm, report = render_recording(raw, trial_key=key)
            if report.get("error") or not report["edu"]:
                raise ValueError(f"Playback failed for {raw.name}: {report}")
            peaks = peak_summary(pcm, report["sample_rate"])
            near = np.count_nonzero(np.abs(peaks - reference) <= 30)
            print(f"{raw.name} | {np.median(peaks):.0f} Hz | {near}/{len(peaks)} windows within 30 Hz")


if __name__ == "__main__":
    main()
