# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Decode a file of AMBE+2 frames to 8 kHz PCM16 WAV.

    python -m ambe2 IN.bin -f DIBIT36 -o OUT.wav [--trace OUT.jsonl] [--raw OUT.raw]
    python -m ambe2 IN.bin -f T49 --declare-clean -o OUT.wav

Frame size follows the stated format (9 bytes for DIBIT36/CODE72, 7 bytes for
INFO49/T49); the format is never guessed. 49-bit input carries no FEC quality, so it
needs --declare-clean (spec §2: only an explicit error-free statement allows e0=e1=0).
"""
import argparse
import json
import sys
import wave

import numpy as np

from .decoder import Decoder, PROFILE_ID, RULE_IDS

FRAME_BYTES = {"DIBIT36": 9, "CODE72": 9, "INFO49": 7, "T49": 7}


def _jsonable(meta):
    out = {}
    for k, v in meta.items():
        if isinstance(v, (np.floating, np.integer)):
            v = v.item()
        elif isinstance(v, tuple):
            v = [x.item() if isinstance(x, (np.floating, np.integer)) else x for x in v]
        out[k] = v
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "encode":
        from .encoder_cli import main as encode_main
        return encode_main(argv[1:])
    ap = argparse.ArgumentParser(prog="python -m ambe2", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("-f", "--format", required=True, choices=sorted(FRAME_BYTES))
    ap.add_argument("-o", "--output", required=True, help="8 kHz mono PCM16 WAV")
    ap.add_argument("--raw", help="also write headerless s16le")
    ap.add_argument("--trace", help="per-frame metadata as JSON lines")
    ap.add_argument("--declare-clean", action="store_true",
                    help="49-bit input: declare every frame error-free (e0=e1=0)")
    args = ap.parse_args(argv)

    size = FRAME_BYTES[args.format]
    with open(args.input, "rb") as source:
        data = source.read()
    if len(data) % size:
        sys.exit(f"{args.input}: {len(data)} bytes is not a multiple of {size} ({args.format})")
    if args.format in ("INFO49", "T49") and not args.declare_clean:
        sys.exit("49-bit input has no FEC quality: pass --declare-clean if the frames are error-free")

    dec = Decoder()
    pcm, counts = [], {}
    trace = open(args.trace, "w", encoding="utf-8") if args.trace else None
    for i in range(len(data) // size):
        r = dec.decode(data[i * size:(i + 1) * size], args.format,
                       declared_clean=args.declare_clean and size == 7)
        pcm.append(r.pcm)
        counts[r.meta["action"]] = counts.get(r.meta["action"], 0) + 1
        if trace:
            trace.write(json.dumps(_jsonable(r.meta)) + "\n")
    if trace:
        trace.close()
    out = np.concatenate(pcm) if pcm else np.zeros(0, "<i2")
    with wave.open(args.output, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(out.tobytes())
    if args.raw:
        open(args.raw, "wb").write(out.tobytes())
    print(f"{PROFILE_ID}: {len(pcm)} frames -> {len(out)} samples, actions {counts}")
    print("rules: " + ", ".join(RULE_IDS))


if __name__ == "__main__":
    main()
