# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Encode an 8 kHz mono PCM16 WAV into explicitly formatted AMBE+2 frames.

    python -m ambe2 encode IN.wav -f DIBIT36 -o OUT.bin [--trace OUT.jsonl]

The final partial frame is rejected unless --pad-last is explicitly selected.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import wave

import numpy as np

from .decoder import FORMATS, N
from .encoder import ENCODER_PROFILE_ID, Encoder


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ambe2 encode", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="8000 Hz, mono, signed 16-bit PCM WAV")
    ap.add_argument("-f", "--format", required=True, choices=FORMATS)
    ap.add_argument("-o", "--output", required=True, help="packed codec frames")
    ap.add_argument("--trace", help="per-frame metadata as UTF-8 JSON lines")
    ap.add_argument("--pad-last", action="store_true", help="zero-pad a final partial frame")
    args = ap.parse_args(argv)
    paths = [Path(p).resolve() for p in (args.input, args.output, args.trace) if p]
    if len(set(paths)) != len(paths):
        ap.error("input, output and trace must be different files")
    try:
        with wave.open(args.input, "rb") as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getcomptype()) \
                    != (8000, 1, 2, "NONE"):
                ap.error("input must be an uncompressed 8000 Hz mono PCM16 WAV")
            expected = w.getnframes() * 2
            raw = w.readframes(w.getnframes())
    except (OSError, wave.Error, EOFError) as exc:
        ap.error(str(exc))
    if len(raw) != expected:
        ap.error("truncated PCM data in WAV")
    pcm = np.frombuffer(raw, dtype="<i2")
    padding = (-len(pcm)) % N
    if padding:
        if not args.pad_last:
            ap.error("sample count must be a multiple of 160; use --pad-last to add zeros")
        pcm = np.pad(pcm, (0, padding))
    encoder = Encoder()
    counts = {}
    with ExitStack() as stack:
        out = stack.enter_context(open(args.output, "wb"))
        trace = stack.enter_context(open(args.trace, "w", encoding="utf-8")) if args.trace else None
        for start in range(0, len(pcm), N):
            r = encoder.encode(pcm[start:start + N], args.format)
            out.write(r.data)
            counts[r.meta["type"]] = counts.get(r.meta["type"], 0) + 1
            if trace:
                trace.write(json.dumps(r.meta, ensure_ascii=False, allow_nan=False) + "\n")
    print(f"{ENCODER_PROFILE_ID}: {len(pcm) // N} frames, {args.format}, "
          f"padding {padding} samples, types {counts}")


if __name__ == "__main__":
    main()
