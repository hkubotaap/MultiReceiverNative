# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare recording listening DSP only; never opens an output device."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.audio.listening_agc import ListeningAgc
from core.audio.listening_enhance import ListenEnhancer
from core.audio.voice_playback import SpeechAgc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args()
    if args.seconds < 1 or args.repeats < 3:
        parser.error("Use positive seconds and at least 3 repeats")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    report = dict(scope="synthetic mono listening DSP; excludes decoding, UI and output device", cases={})
    for rate in (8000, 48000):
        t = np.arange(rate*args.seconds+37) / rate
        rng = np.random.default_rng(71)
        envelope = 100 + 5500*(.5+.5*np.sin(2*np.pi*.7*t))
        source = (envelope*np.sin(2*np.pi*217*t)+rng.normal(0, 80, len(t))).astype(np.int16)
        for mode in (("agc", "tone", "noise", "all", "speech") if rate == 8000 else ("agc", "tone", "noise", "all")):
            settings = dict(listen_gain_db=6, listen_low_cut_hz=260, listen_high_cut_hz=2800,
                            listen_clarity_db=6, listen_compression=60) if mode in ("tone", "all") else {}
            if mode in ("noise", "all"):
                settings["listen_noise_percent"] = 60
            timings = dict(original=[], native=[])
            outputs = {}
            for iteration in range(args.repeats+2):
                order = (False, True) if iteration % 2 else (True, False)
                for enabled in order:
                    # Include native curve/window setup in the first block; warm
                    # trials retain immutable cached tables, as actual playback does.
                    started = time.perf_counter()
                    agc = ListeningAgc(rate, native=enabled)
                    speech = SpeechAgc(native=enabled)
                    enhancer = ListenEnhancer(rate, native=enabled)
                    enhancer.configure(settings)
                    pieces = []
                    boundaries = [0, min(len(source), rate*16//100)]
                    boundaries += list(range(boundaries[-1]+rate*256//100, len(source), rate*256//100))
                    boundaries += [len(source)]
                    for first, last in zip(boundaries, boundaries[1:]):
                        pcm = source[first:last]
                        if mode in ("agc", "all"):
                            pcm = agc.process(pcm)
                        if mode == "speech":
                            pcm = speech.process(pcm)
                        if mode != "agc":
                            pcm = np.frombuffer(enhancer.process(pcm.tobytes()), '<i2')
                        pieces.append(pcm)
                    output = np.concatenate(pieces)
                    elapsed = (time.perf_counter()-started)*1000
                    name = "native" if enabled else "original"
                    outputs[name] = output
                    if iteration >= 2:
                        timings[name].append(elapsed)
            difference = outputs["native"].astype(np.int32)-outputs["original"].astype(np.int32)
            report["cases"][f"{rate}_{mode}"] = dict(samples=len(source),
                max_pcm_difference=int(np.abs(difference).max()), differing_samples=int(np.count_nonzero(difference)),
                median_ms={name: round(statistics.median(values), 3) for name, values in timings.items()}, samples_ms=timings)
    manifest = Path(__file__).resolve().parents[1] / "core/audio/native/listening_dsp.json"
    report["adapter"] = json.loads(manifest.read_text(encoding="utf-8"))
    (args.output_dir / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({name: dict(data["median_ms"], max_pcm_difference=data["max_pcm_difference"],
                              differing_samples=data["differing_samples"]) for name, data in report["cases"].items()}))


if __name__ == "__main__":
    main()
