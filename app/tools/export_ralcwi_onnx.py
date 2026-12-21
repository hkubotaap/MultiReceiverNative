# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Export the RALCWI wave vocoder's network (one 36-byte packet per call) to ONNX and check it.

The graph covers everything up to the complex spectra of one packet's 8 frames; the inverse FFT
(n_fft 320, Hann), the overlap-add and the PCM rounding stay outside (C++ does them).

  inputs : packet_inputs (1, 4, INPUT_SIZE), gru_state (layers, 1, hidden),
           history (blocks, 1, kernel-1, hidden)
  outputs: spec_re, spec_im (1, 8, 161), gru_state_out, history_out

Run with the bundled Python:  python app/tools/export_ralcwi_onnx.py [checkpoint] [output.onnx]
The check streams random valid-looking packets through PyTorch and onnxruntime and reports the
largest difference of the final PCM (int16 after the same overlap-add).
"""
import json
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vocoders" / "ralcwi_ai"))

from ralcwi_ai.layout import Layout  # noqa: E402
from ralcwi_ai.wave_model import (HOP, INPUT_SIZE, N_FFT, StreamState, load_wave_model,  # noqa: E402
                                  packet_inputs, stream_packet)

DEFAULT_CHECKPOINT = ROOT / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6" / "decoder.pt"


class PacketGraph(nn.Module):
    """WaveVocoder.frames for one packet with the state as tensors."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, inputs, gru_state, history):
        m = self.model
        histories = [history[i] for i in range(len(m.blocks))]
        spectra, (gru_out, new_histories) = m.frames(inputs, (gru_state, histories))
        return spectra.real, spectra.imag, gru_out, torch.stack(new_histories)


class PacketGraphReal(PacketGraph):
    """Same without complex tensors (the ONNX exporter has no complex dtype)."""

    def forward(self, inputs, gru_state, history):
        import math
        m = self.model
        x = m.input(inputs)
        x, gru_out = m.memory(x, gru_state)
        b, s, d = x.shape
        x = m.expand(x).reshape(b, s * 2, d)
        outs = []
        for i, block in enumerate(m.blocks):
            x, h = block(x, history[i])
            outs.append(h)
        out = m.head(m.norm(x))
        bins = out.shape[-1] // 3
        log_magnitude, real, imaginary = out.split(bins, dim=-1)
        magnitude = torch.exp(log_magnitude.clamp(max=6.0))
        # polar(magnitude, atan2(imag, real + 1e-9)) without atan2/cos/sin:
        # (real + 1e-9, imag) / hypot(...) is the same unit vector.
        re = real + 1e-9
        norm = torch.sqrt(re * re + imaginary * imaginary)
        safe = torch.where(norm > 0, norm, torch.ones_like(norm))
        unit_re = torch.where(norm > 0, re / safe, torch.ones_like(norm))
        unit_im = torch.where(norm > 0, imaginary / safe, torch.zeros_like(norm))
        return magnitude * unit_re, magnitude * unit_im, gru_out, torch.stack(outs)


def export(checkpoint, output):
    model, ckpt = load_wave_model(checkpoint)
    cfg = ckpt["config"]
    hidden, layers, blocks = cfg["hidden"], cfg["layers"], cfg["blocks"]
    kernel = model.blocks[0].kernel
    graph = PacketGraphReal(model).eval()
    example = (torch.zeros(1, 4, INPUT_SIZE), torch.zeros(layers, 1, hidden),
               torch.zeros(blocks, 1, kernel - 1, hidden))
    torch.onnx.export(graph, example, str(output), opset_version=17, dynamo=False,
                      input_names=["inputs", "gru_state", "history"],
                      output_names=["spec_re", "spec_im", "gru_state_out", "history_out"])
    return model, ckpt, (hidden, layers, blocks, kernel)


def overlap_add_packet(frames, tail, window_sq):
    """The streaming overlap-add of ralcwi_ai.wave_model.stream_packet, in numpy float32."""
    overlap = N_FFT - HOP
    if tail is None:
        tail = (np.zeros(overlap, np.float32), np.zeros(overlap, np.float32))
    length = overlap + len(frames) * HOP
    buffer = np.zeros(length, np.float32)
    weights = np.zeros(length, np.float32)
    buffer[:overlap] += tail[0]
    weights[:overlap] += tail[1]
    for i, frame in enumerate(frames):
        buffer[i * HOP:i * HOP + N_FFT] += frame
        weights[i * HOP:i * HOP + N_FFT] += window_sq
    done = len(frames) * HOP
    w = weights[:done]
    audio = np.where(w > 0.1, buffer[:done] / np.maximum(w, 0.1), 0).astype(np.float32)
    return audio, (buffer[done:].copy(), weights[done:].copy())


def raw_packets(path):
    """36-byte packets of a RALCWI .t98raw recording (52-byte header)."""
    data = Path(path).read_bytes()
    if data[:8] != b"T98RAW03" or (len(data) - 52) % 36:
        raise ValueError("not a RALCWI 4x9 recording: %s" % path)
    return [np.frombuffer(data[i:i + 36], np.uint8) for i in range(52, len(data), 36)]


def check(model, ckpt, dims, onnx_path, packets=120, seed=1, recording=None):
    import onnxruntime as ort
    hidden, layers, blocks, kernel = dims
    layout = Layout(ckpt["layout"])
    rng = np.random.default_rng(seed)
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    window_sq = (model.window ** 2).numpy()
    window = model.window.numpy()

    state = StreamState()
    gru = np.zeros((layers, 1, hidden), np.float32)
    history = np.zeros((blocks, 1, kernel - 1, hidden), np.float32)
    tail = None
    worst_pcm = 0.0
    pcm_mismatch = 0
    pcm_max = 0
    source = raw_packets(recording) if recording else None
    for n in range(len(source) if source else packets):
        payload = source[n] if source else rng.integers(0, 256, 36, dtype=np.uint8)
        inputs = packet_inputs(layout, payload[None])[None].astype(np.float32)
        with torch.inference_mode():
            reference = stream_packet(model, torch.from_numpy(inputs), state).numpy()
        spec_re, spec_im, gru, history = session.run(None, {"inputs": inputs, "gru_state": gru, "history": history})
        spectra = spec_re[0] + 1j * spec_im[0]
        frames = np.fft.irfft(spectra, n=N_FFT).astype(np.float32) * window
        audio, tail = overlap_add_packet(frames, tail, window_sq)
        worst_pcm = max(worst_pcm, float(np.abs(audio - reference).max()))
        a = np.rint(np.clip(audio, -1, 32767 / 32768) * 32768).astype(np.int16)
        r = np.rint(np.clip(reference, -1, 32767 / 32768) * 32768).astype(np.int16)
        pcm_mismatch += int(np.count_nonzero(a != r))
        pcm_max = max(pcm_max, int(np.abs(a.astype(np.int32) - r).max()))
    return worst_pcm, pcm_mismatch, pcm_max, (len(source) if source else packets) * 640


def main():
    checkpoint = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CHECKPOINT
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else checkpoint.with_name("ralcwi_packet.onnx")
    model, ckpt, dims = export(checkpoint, output)
    layout_path = output.with_name("ralcwi_layout.json")
    layout_path.write_text(json.dumps(ckpt["layout"]), encoding="utf-8")
    print("layout", layout_path)
    print("exported", output, output.stat().st_size, "bytes; hidden/layers/blocks/kernel =", dims)
    for label, recording in [("random", None)] + [(Path(r).name, r) for r in sys.argv[3:]]:
        worst, mismatches, pcm_max, total = check(model, ckpt, dims, output, recording=recording)
        print(f"{label}: float max |diff| {worst:.3e}; int16 differing {mismatches}/{total}, largest {pcm_max} LSB")


if __name__ == "__main__":
    main()
