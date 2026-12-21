# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""NCD-LUT native C worker (v2/v3): current/past INFO49 -> learned tables -> DSP -> PCM.

R/D/C/Q is the neural_vocoder transport protocol. Chunked requests still decode
one frame at a time. Neural frameworks, GPU runtimes and legacy tables are denied.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.analysis.neural_vocoder_worker import DenyLegacy, exact, MAX_REQUEST_FRAMES


class DenyInference(DenyLegacy):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in ("torch", "numba", "tensorflow", "jax", "onnxruntime", "cupy", "vendor"):
            raise ImportError("neural/GPU/legacy module forbidden in NCD-LUT inference: " + fullname)
        return super().find_spec(fullname, path, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--native-library", type=Path, required=True)
    # Runtime folder matching the DLL ABI, plus the profile's verified DLL.
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--profile", default="NCD-LUT-v2")
    parser.add_argument("--title", default="NCD-LUT v2")
    parser.add_argument("--library-sha256", required=True)
    parser.add_argument("--default-library", required=True)
    args = parser.parse_args()
    out, stdin = sys.stdout.buffer, sys.stdin.buffer
    sys.stdout = sys.stderr

    def hello(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    try:
        started = time.perf_counter()
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[name] = "1"
        sys.meta_path.insert(0, DenyInference())
        from core.analysis.ncd_lut import (Profile, RESEARCH_DIR, read_native_library, read_runtime,
                                           read_selection, transport)
        profile = Profile(args.profile, args.title, args.default_library, args.library_sha256,
                          "", str(args.runtime_dir))
        _, selected, tables = read_selection(args.root, args.selection, profile)
        library = read_native_library(args.root, args.native_library, profile)
        runtime = read_runtime(args.root, profile)
        sys.path.insert(0, str(args.root / RESEARCH_DIR))
        sys.path.insert(0, str(runtime))  # wins over the research copy for this ABI
        import numpy as np
        from threadpoolctl import threadpool_limits
        from native_codebook_runtime import NativeARCodebookDecoder, bytes_pointer
        decoder = NativeARCodebookDecoder(tables, library)
        limits = threadpool_limits(limits=1)
        decoder.decode(np.zeros(49, np.uint8))
        decoder.reset()
    except Exception as exc:
        hello({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    hello({"ready": True, "profile": profile.id, "device": "CPU", "device_type": "cpu", "backend": "NativeARCodebookDecoder",
           "native_library": str(library), "native_library_sha256": transport._sha256(library),
           "runtime": str(runtime), "abi": int(decoder.native.dll.ncd_abi_version()),
           "selected": selected["label"], "receiver_neural_inference": False, "future_frames": 0,
           "build_seconds": round(time.perf_counter() - started, 3)})
    zeros = np.zeros(160, dtype="<f4")

    def decode(bits):
        kind = decoder.native.dll.ncd_frame_kind(bytes_pointer(bits))
        if kind < 0:
            return 2, zeros
        try:
            pcm = np.asarray(decoder.decode(bits), dtype="<f4")
            if pcm.shape != (160,) or not np.isfinite(pcm).all():
                raise ValueError(f"{profile.title}が有限な160標本を返しませんでした。")
            return (1 if kind == 0 else 0), pcm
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
