# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""CUDA Graph / CPU NCD-Stream worker. Each frame uses current/past INFO49 only.

Uses the neural_vocoder R/D/C/Q protocol. C requests reduce IPC overhead while
calling the streaming decoder once per frame, in the original order.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.analysis.neural_vocoder_worker import DenyLegacy, exact, MAX_REQUEST_FRAMES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    args = parser.parse_args()
    out, stdin = sys.stdout.buffer, sys.stdin.buffer
    sys.stdout = sys.stderr

    def hello(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    try:
        started = time.perf_counter()
        # Keep compiler caches in our temporary area; never write into ambe_ai.
        os.environ.setdefault("NUMBA_CACHE_DIR", str(Path(tempfile.gettempdir()) / "dcr-ncd-stream-cache"))
        if os.name == "nt":
            os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "backend:native")
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[name] = "1"
        sys.meta_path.insert(0, DenyLegacy())
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from core.analysis.ncd_stream import read_selection
        _, selected, files, _ = read_selection(args.root, args.selection)
        sys.path.insert(0, str(args.root / "research/table_free_decoder"))
        import numpy as np
        import torch
        from threadpoolctl import threadpool_limits
        from synth import frame_kind
        torch.set_num_threads(1)
        torch.set_num_interop_threads(1)
        limits = threadpool_limits(limits=1)
        device = "cuda" if args.device != "cpu" and torch.cuda.is_available() else "cpu"
        if args.device == "cuda" and device != "cuda":
            raise RuntimeError("CUDA対応GPUを使用できません。")
        if device == "cuda":
            from graph_waveform import CudaGraphWaveformDecoder
            torch.backends.cudnn.enabled = False
            torch.backends.cuda.matmul.allow_tf32 = False
            torch.backends.cudnn.allow_tf32 = False
            decoder = CudaGraphWaveformDecoder(files["base"], files["envelope"], files["voice"],
                                              voicing_scale=float(selected["voicing_scale"]), contrast=0.)
            backend = "CudaGraphWaveformDecoder"
        else:
            from compiled_receiver import CompiledReceiver
            decoder = CompiledReceiver(args.selection.parent, "selected")
            backend = "CompiledReceiver"
        decoder.decode(np.zeros(49, np.uint8))
        decoder.reset()
    except Exception as exc:
        hello({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    hello({"ready": True, "device": torch.cuda.get_device_name(0) if device == "cuda" else "CPU",
           "device_type": device, "backend": backend, "torch": torch.__version__, "selected": selected["label"],
           "build_seconds": round(time.perf_counter() - started, 3), "future_frames": 0})
    zeros = np.zeros(160, dtype="<f4")

    def decode(bits):
        try:
            kind = frame_kind(bits)
        except ValueError:
            return 2, zeros
        try:
            pcm = np.asarray(decoder.decode(bits), dtype="<f4")
            if pcm.shape != (160,) or not np.isfinite(pcm).all():
                raise ValueError("NCD-Streamが有限な160標本を返しませんでした。")
            return (1 if kind == "zero" else 0), pcm
        except Exception as exc:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return 3, zeros

    try:
        while True:
            try:
                op = exact(stdin, 1)
            except EOFError:
                break
            if op == b"Q":
                break
            if op == b"R":
                decoder.reset()
                out.write(b"K")
            elif op in (b"D", b"C"):
                count = struct.unpack("<I", exact(stdin, 4))[0] if op == b"C" else 1
                if not 1 <= count <= MAX_REQUEST_FRAMES:
                    raise ValueError("Invalid frame count")
                frames = np.frombuffer(exact(stdin, count * 49), dtype=np.uint8).reshape(count, 49)
                pcm = np.zeros((count, 160), dtype="<f4")
                kinds = bytearray()
                for i, bits in enumerate(frames):
                    kind, pcm[i] = decode(bits)
                    kinds.append(kind)
                out.write(kinds + pcm.tobytes())
            else:
                raise ValueError(f"Unknown request {op!r}")
            out.flush()
    finally:
        limits.restore_original_limits()
    return 0


if __name__ == "__main__":
    sys.exit(main())
