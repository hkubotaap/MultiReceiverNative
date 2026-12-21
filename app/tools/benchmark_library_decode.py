# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare ordinary recording playback decoding without opening an audio device."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.crypto.secret_key import parse_secret_key
from post_decode import IndependentCodec, read_raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("--key", default="0")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("--repeats must be at least 3")
    key = parse_secret_key(args.key)
    _, frames, _, _ = read_raw(args.raw)
    if not frames:
        parser.error("Recording is empty")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    times = {name: dict(first=[], total=[]) for name in ("original", "native")}
    reference = None
    codec_path = None
    # Follow the existing UI's 2-burst first block, then 32-burst blocks.
    for iteration in range(args.repeats + 2):
        names = ("original", "native") if iteration % 2 else ("native", "original")
        for name in names:
            start = time.perf_counter()
            codec = IndependentCodec(native=name == "native")
            pcm = codec.decode(frames[:2], key)
            first = (time.perf_counter() - start) * 1000
            for index in range(2, len(frames), 32):
                pcm.extend(codec.decode(frames[index:index + 32], key))
            total = (time.perf_counter() - start) * 1000
            if name == "native" and not codec.native_batches:
                raise RuntimeError("Selected backend cannot use native batching")
            if reference is None:
                reference = pcm
            assert pcm == reference
            codec_path = Path(codec.engine.decoder._lib._name)
            if iteration >= 2:
                times[name]["first"].append(first)
                times[name]["total"].append(total)
    manifest_path = Path(__file__).resolve().parents[1] / "core/audio/native/library_decode.json"
    report = dict(scope="codec creation + progressive decode only; excludes file read, CRC, gain and audio device",
        frames=len(frames), samples=len(reference), exact_pcm=True, repeats=args.repeats,
        codec_sha256=hashlib.sha256(codec_path.read_bytes()).hexdigest(),
        adapter=json.loads(manifest_path.read_text(encoding="utf-8")),
        timing_ms={name: {metric: dict(median=round(statistics.median(values), 3), samples=values)
                         for metric, values in metrics.items()} for name, metrics in times.items()})
    (args.output_dir / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({name: {metric: data["median"] for metric, data in metrics.items()}
                      for name, metrics in report["timing_ms"].items()}))


if __name__ == "__main__":
    main()
