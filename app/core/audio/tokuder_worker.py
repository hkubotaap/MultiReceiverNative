# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
# Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
#   connection of the model to the receiver (live playback).
# Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Worker for the TOKUDER neural decoder (tallcat4/tokuder-neurodec): live, call by call.

Run by core.audio.tokuder_live with a Python that has PyTorch. It imports only the tokuder_neurodec
package under ``--root`` and does no numpy arithmetic (the bundled numpy and torch bring two OpenMP
runtimes; the audio service does the FEC). Binary protocol on stdin/stdout:

  start    one JSON line: {"ready": true, ...} or {"error": "..."}
  b"P" + <IBI> call, final, n + n * 48 bytes (0/1 info48, n a multiple of 4, slot 0 first)
           -> <I> m + m int16: the call's newly final 8 kHz samples (final: all of them, then forgotten)
  b"X" + <I> call  -> b"K" (forget a call)
  b"Q"     quit

Live decoding re-runs the causal model on a window: WARMUP_FRAMES of already played history plus the
new frames, and plays only samples no later frame can change (HOLD_SAMPLES before the end: 1 frame of
look-ahead + the iSTFT overlap, 416 samples). The model's harmonic excitation is made continuous over
the windows: its phase is joined to the last played sample, and its noise is drawn per RF frame from
a per-call seed, so every window sees the same noise for the same frame. With 40 frames of warm-up
the output matches decoding the whole call at once within about 42 dB SNR (test_tokuder_live).
"""
import argparse
import json
import math
import struct
import sys
import time
import types
from pathlib import Path

FRAME = 160
SLOTS = 4
BLOCK = FRAME * SLOTS
WARMUP_FRAMES = 40
HOLD_SAMPLES = 480
MAX_PUSH_FRAMES = 4 * 750        # one minute in one request
MODEL = "models/tokuder48_causal_v1.pt"


def exact(stream, size):
    data = bytearray()
    while len(data) < size:
        block = stream.read(size - len(data))
        if not block:
            raise EOFError()
        data.extend(block)
    return bytes(data)


class Stream:
    """One call: info48 history, samples already played and the excitation phase at the last one."""

    def __init__(self, seed):
        self.seed = seed
        self.frames = []      # float rows of 48, frames[0] is absolute frame self.base
        self.base = 0
        self.count = 0        # frames received
        self.emitted = 0      # samples played
        self.phase = 0.0      # excitation phase at sample emitted - 1
        self.noise = {}       # RF frame -> noise tensor


def install(model, torch):
    """Patch the excitation (harmonic mode, causal) for windowed decoding; see the module doc."""
    excitation = model.generator.excitation
    if excitation is None or excitation.mode != "harmonic" or not excitation.causal:
        raise ValueError("このTOKUDERモデルの励振方式には対応していません（因果的なharmonicのみ）。")

    def waveform(self, f0_hz, voiced):
        state = self._window
        n = f0_hz.shape[1] * self.spf
        f0, v = f0_hz.clamp_min(1.0).float(), voiced.float()

        def ramp(x):
            x = torch.cat([x[:, :1], x], 1)[:, None]
            return torch.nn.functional.interpolate(x, size=n + 1, mode="linear", align_corners=True)[:, 0, 1:]
        f0_s, v_s = ramp(f0), ramp(v)
        phase = torch.cumsum(2 * math.pi * f0_s.double() / self.sr, dim=1)
        join = state["join"]
        if join > 0:
            phase = phase + (state["target"] - phase[0, join - 1])
        phase = torch.remainder(phase, 2 * math.pi)
        state["phase"] = phase[0]
        phase = phase.float()
        noise = state["noise"][:n][None]
        k = torch.arange(1, self.max_harmonics + 1, dtype=torch.float32, device=f0.device)
        harm = torch.sin(phase[:, :, None] * k)
        band = (f0_s[:, :, None] * k < self.sr / 2).float()
        n_active = band.sum(dim=2, keepdim=True).clamp_min(1.0)
        periodic = (harm * band).sum(dim=2) / n_active.sqrt().squeeze(2)
        mixed = (v_s * periodic + (1 - v_s) * self.noise_level * noise * 10 + v_s * self.noise_level * noise)
        return mixed, periodic, noise

    excitation.waveform = types.MethodType(waveform, excitation)
    return excitation


class Engine:
    def __init__(self, model, torch, device="cpu"):
        self.model, self.torch, self.device = model, torch, device
        self.excitation = install(model, torch)
        self.calls = {}

    def _noise(self, stream, first, count):
        torch = self.torch
        parts = []
        for k in range(first, first + count):
            block = stream.noise.get(k)
            if block is None:
                generator = torch.Generator().manual_seed((stream.seed * 1_000_003 + k) & 0x7FFFFFFFFFFFFFFF)
                block = stream.noise[k] = torch.randn(BLOCK, generator=generator)
            parts.append(block)
        return torch.cat(parts).to(self.device)

    def push(self, call, rows, final):
        """rows: list of 48-value lists. Returns the newly final samples as float values in [-1, 1]."""
        torch = self.torch
        stream = self.calls.get(call)
        if stream is None:
            stream = self.calls[call] = Stream(call)
        stream.frames.extend(rows)
        stream.count += len(rows)
        settled = stream.count * FRAME if final else max(0, stream.count * FRAME - HOLD_SAMPLES)
        out = []
        if settled > stream.emitted and stream.count:
            start = max(stream.base, (stream.emitted // FRAME - WARMUP_FRAMES) // SLOTS * SLOTS)
            window = stream.frames[start - stream.base:]
            self.excitation._window = {
                "join": stream.emitted - start * FRAME, "target": stream.phase,
                "noise": self._noise(stream, start // SLOTS, -(-len(window) // SLOTS))}
            with torch.no_grad():
                bits = torch.tensor(window, dtype=torch.float32, device=self.device)[None]
                wav = self.model(bits)[0].float().clamp(-1, 1).cpu()
            first, last = stream.emitted - start * FRAME, settled - start * FRAME
            out = wav[first:last]
            stream.phase = float(self.excitation._window["phase"][last - 1])
            stream.emitted = settled
            keep = max(stream.base, (stream.emitted // FRAME - WARMUP_FRAMES) // SLOTS * SLOTS)
            del stream.frames[:keep - stream.base]
            for k in [k for k in stream.noise if k < keep // SLOTS]:
                del stream.noise[k]
            stream.base = keep
        if final:
            self.calls.pop(call, None)
        return out

    def forget(self, call):
        self.calls.pop(call, None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="tokuder-neurodec folder (package + models)")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()
    out = sys.stdout.buffer
    sys.stdout = sys.stderr           # nothing else may write into the binary channel
    stdin = sys.stdin.buffer

    def hello(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    try:
        started = time.perf_counter()
        sys.path.insert(0, str(args.root))
        import torch
        torch.set_num_threads(max(1, args.threads))
        from tokuder_neurodec import load
        model_path = args.root / args.model
        model = load(model_path, "cpu")
        engine = Engine(model, torch)
        engine.push(0, [[0.0] * 48] * 8, True)    # warm the kernels
        hello({"ready": True, "torch": torch.__version__, "model": model_path.stem,
               "build_seconds": round(time.perf_counter() - started, 3)})
    except Exception as exc:
        hello({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    while True:
        try:
            op = exact(stdin, 1)
            if op == b"Q":
                break
            if op == b"X":
                engine.forget(struct.unpack("<I", exact(stdin, 4))[0])
                out.write(b"K")
                out.flush()
                continue
            if op != b"P":
                break
            call, final, count = struct.unpack("<IBI", exact(stdin, 9))
            if count % SLOTS or count > MAX_PUSH_FRAMES:
                break                     # a desynchronized stream cannot be recovered
            data = exact(stdin, 48 * count)
        except EOFError:
            break
        rows = [list(data[i:i + 48]) for i in range(0, len(data), 48)]
        try:
            if any(value > 1 for value in data):
                raise ValueError("info48 must be 0/1")
            wav = engine.push(call, rows, bool(final))
            pcm = (wav * 32767.0).round().to(engine.torch.int16).numpy().tobytes() if len(wav) else b""
        except Exception as exc:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            engine.forget(call)
            pcm = b""
        out.write(struct.pack("<I", len(pcm) // 2) + pcm)
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
