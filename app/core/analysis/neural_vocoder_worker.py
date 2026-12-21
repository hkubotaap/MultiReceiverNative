# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""GPU worker for the ambe_ai neural AMBE+2 vocoder (CUDA PyTorch, 20 ms frames).

Run by core.analysis.neural_vocoder with a Python that has CUDA PyTorch; it imports only the
ambe_ai research code (``--root``), never this application's codecs.

Protocol on the binary stdin/stdout:
  start  worker writes one JSON line: {"ready": true, ...} or {"error": "..."}
  b"R"   reset the stream state                    -> b"K"
  b"D" + 49 bytes of 0/1 (INFO49, MSB first)      -> 1 status byte + 160 float32 (little endian)
         one frame through the CUDA Graph decoder (built on first use; lowest latency)
  b"C" + uint32 n + n * 49 bytes                  -> n status bytes + n * 160 float32
         n frames in order through the time-chunked decoder (DeviceWaveformDecoder.decode_chunk): the
         same causal model, many frames per GPU call; for offline use where all frames are known
  status 0 = voice, 1 = zero frame (silence), 2 = unsupported frame (tone/erasure/reserved; state not
  advanced, zeros returned), 3 = error (message on stderr, zeros returned)
  b"Q"   quit
A stream uses one of D or C between resets: the two decoders keep separate states.
"""
import argparse
import importlib.abc
import json
import os
from pathlib import Path
import struct
import sys
import time

if os.name == "nt":
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "backend:native")

CHUNK_FRAMES = 256          # frames per GPU call in C requests (bounds GPU memory)
MAX_REQUEST_FRAMES = 4096


class DenyLegacy(importlib.abc.MetaPathFinder):
    """The neural decoder must not read the original tables (ambe_ai rule)."""
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "ambe2" or fullname.startswith("ambe2."):
            raise ImportError("legacy codec forbidden in neural inference")
        return None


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
    parser.add_argument("--root", type=Path, required=True, help="ambe_ai project folder")
    parser.add_argument("--selection", type=Path, required=True,
                        help="frozen_selection.json: base / envelope / voice paths (project-relative) and settings")
    parser.add_argument('--device', choices=('auto', 'cpu', 'cuda'), default='auto')
    args = parser.parse_args()
    out = sys.stdout.buffer
    sys.stdout = sys.stderr          # nothing else may write into the binary channel
    stdin = sys.stdin.buffer

    def hello(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    try:
        started = time.perf_counter()
        for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
            os.environ[name] = '1'
        sys.meta_path.insert(0, DenyLegacy())
        sys.path.insert(0, str(args.root / "research/table_free_decoder"))
        import numpy as np
        import torch
        target = 'cuda' if args.device != 'cpu' and torch.cuda.is_available() else 'cpu'
        if args.device == 'cuda' and target != 'cuda':
            raise RuntimeError(f"CUDAを使えません（PyTorch {torch.__version__}）。")
        from synth import frame_kind
        torch.set_num_threads(1)
        torch.set_num_interop_threads(1)
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        torch.backends.cudnn.deterministic = True
        selection = json.loads(args.selection.read_text(encoding="utf-8"))
        if selection.get("architecture") != "tuned":
            raise RuntimeError("このワーカーは選択済みのtuned構成だけに対応します。")
        # The base/voice pairing is checked by the decoders (voice head records the base hash).
        paths = (args.root / selection["base"], args.root / selection["envelope"], args.root / selection["voice"])
        settings = dict(contrast=float(selection.get("contrast", 0.)), voicing_scale=float(selection.get("voicing_scale", 2.)))
        if target == 'cuda':
            from device_waveform import DeviceWaveformDecoder
            chunked = DeviceWaveformDecoder(*paths, device="cuda", **settings)
            chunked.decode_chunk(np.zeros((4, 49), np.float32) + np.array([0] * 6 + [1] * 43, np.float32))
        else:
            from tuned_waveform import TunedWaveformDecoder
            chunked = TunedWaveformDecoder(*paths, **settings)
        chunked.reset()
        if target == 'cuda':
            torch.cuda.synchronize()
    except Exception as exc:
        hello({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    hello({"ready": True, "device": torch.cuda.get_device_name(0) if target == 'cuda' else 'CPU',
           "device_type": target, "torch": torch.__version__,
           "backend": 'TunedWaveformDecoder' if target == 'cpu' else 'DeviceWaveformDecoder / CudaGraphWaveformDecoder',
           "frozen_at": selection.get("frozen_at"), "envelope": selection["envelope"],
           "build_seconds": round(time.perf_counter() - started, 3)})
    graph = None
    zeros = np.zeros(160, dtype="<f4")

    def kinds(frames):
        """Per frame: 0 voice / 1 zero / 2 unsupported, as frame_kind classifies it."""
        result = []
        for bits in frames:
            try:
                result.append(1 if frame_kind(bits) == "zero" else 0)
            except ValueError:
                result.append(2)
        return result

    while True:
        try:
            op = exact(stdin, 1)
        except EOFError:
            break
        if op == b"Q":
            break
        if op == b"R":
            chunked.reset()
            if graph is not None:
                graph.reset()
            out.write(b"K")
        elif op == b"D":
            bits = np.frombuffer(exact(stdin, 49), dtype=np.uint8)
            kind = kinds([bits])[0]
            if kind == 2:
                out.write(b"\x02" + zeros.tobytes())       # tone/erasure: not covered by the neural decoder
            else:
                try:
                    if target == 'cpu':
                        pcm = chunked.decode(bits.astype(np.float32))
                    else:
                        if graph is None:
                            from graph_waveform import CudaGraphWaveformDecoder
                            graph = CudaGraphWaveformDecoder(*paths, **settings)
                        pcm = graph.decode(bits.astype(np.float32))
                    out.write(bytes((kind,)) + np.asarray(pcm, dtype="<f4").tobytes())
                except Exception as exc:          # keep the stream alive; the caller counts it
                    print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                    out.write(b"\x03" + zeros.tobytes())
        elif op == b"C":
            count = struct.unpack("<I", exact(stdin, 4))[0]
            if not 1 <= count <= MAX_REQUEST_FRAMES:
                print(f"bad frame count {count}", file=sys.stderr, flush=True)
                break
            frames = np.frombuffer(exact(stdin, 49 * count), dtype=np.uint8).reshape(count, 49)
            status = kinds(frames)
            pcm = np.zeros((count, 160), dtype="<f4")
            # Runs of decodable frames go through the chunked decoder in order; an unsupported frame
            # neither produces audio nor advances the state, exactly as one D request would.
            start = 0
            while start < count:
                if status[start] == 2:
                    start += 1
                    continue
                end = start
                while end < count and status[end] != 2 and end - start < CHUNK_FRAMES:
                    end += 1
                try:
                    if target == 'cpu':
                        pcm[start:end] = np.stack([chunked.decode(bits.astype(np.float32)) for bits in frames[start:end]])
                    else:
                        pcm[start:end] = chunked.decode_chunk(frames[start:end].astype(np.float32)).reshape(end - start, 160)
                except Exception as exc:
                    print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                    status[start:end] = [3] * (end - start)
                start = end
            out.write(bytes(status) + pcm.tobytes())
        else:
            print(f"unknown request {op!r}", file=sys.stderr, flush=True)
            break
        out.flush()
    if target == 'cuda':
        torch.cuda.synchronize()
    return 0


if __name__ == "__main__":
    sys.exit(main())
