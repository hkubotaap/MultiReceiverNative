# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Worker for ambe2-neurodec (tallcat4/ambe2-neurodec), the neural AMBE+2 2450 bps decoder.

Run by core.analysis.neurodec with a Python that has PyTorch; it imports only the bundled upstream
package (``--root``), never this application's codecs. Same binary protocol as neural_vocoder_worker:
  start  worker writes one JSON line: {"ready": true, ...} or {"error": "..."}
  b"R"   reset                                     -> b"K"
  b"D" + 49 bytes of 0/1 (INFO49, ambe_d order)   -> status 3 (the model decodes whole runs only) + 160 zeros
  b"C" + uint32 n + n * 49 bytes                  -> n status bytes + n * 160 float32
         one run in order (the reference decoder and the causal network see the run from its first frame)
  b"Q"   quit
status 0 = voice, 3 = error. Each C request is an independent run; frames are never reordered or dropped.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import time

MAX_REQUEST_FRAMES = 200000    # 66 min; a run is one request so the network sees it whole
SEED = 0   # the vocoder's excitation noise; fixed so repeated runs give the same PCM on a device


def exact(stream, size):
    data = bytearray()
    while len(data) < size:
        block = stream.read(size - len(data))
        if not block:
            raise EOFError()
        data.extend(block)
    return bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="bundled ambe2-neurodec source folder")
    parser.add_argument("--selection", type=Path, required=True, help="model .pt (the .json beside it is the architecture)")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    args = parser.parse_args()
    out = sys.stdout.buffer
    sys.stdout = sys.stderr          # nothing else may write into the binary channel
    stdin = sys.stdin.buffer

    def hello(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    try:
        started = time.perf_counter()
        sys.path.insert(0, str(args.root))
        import numpy as np
        import torch
        if args.device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(f"CUDAを使えません（PyTorch {torch.__version__}）。")
        device = "cuda" if args.device != "cpu" and torch.cuda.is_available() else "cpu"
        from ambe2_neurodec import blip25, decode, load
        if not blip25.LIB.is_file():
            raise FileNotFoundError(f"参照復号DLLがありません: {blip25.LIB}")
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        model = load(args.selection, device)
        warm = np.zeros((8, 49), np.uint8)
        decode(model, warm, None, device, seed=SEED)   # warm kernels
        info = {"ready": True, "device": torch.cuda.get_device_name(0) if device == "cuda" else "CPU",
                "device_type": device, "torch": torch.__version__, "backend": "ambe2-neurodec " + args.selection.stem,
                "build_seconds": round(time.perf_counter() - started, 3)}
    except Exception as exc:
        hello({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    hello(info)
    while True:
        try:
            op = exact(stdin, 1)
        except EOFError:
            break
        if op == b"Q":
            break
        if op == b"R":
            out.write(b"K")
            out.flush()
        elif op == b"D":
            exact(stdin, 49)
            out.write(b"\x03" + bytes(640))
            out.flush()
        elif op == b"C":
            count = struct.unpack("<I", exact(stdin, 4))[0]
            if not 0 < count <= MAX_REQUEST_FRAMES:
                break                 # a desynchronized stream cannot be recovered
            bits = np.frombuffer(exact(stdin, 49 * count), np.uint8).reshape(count, 49)
            try:
                if bits.max() > 1:
                    raise ValueError("INFO49 must be 0/1")
                wav = decode(model, bits.copy(), None, device, seed=SEED)
                values = np.asarray(wav, dtype="<f4").reshape(count, 160)
                status = bytes(count)
            except Exception as exc:
                print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                values = np.zeros((count, 160), "<f4")
                status = b"\x03" * count
            out.write(status + values.tobytes())
            out.flush()
        else:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
