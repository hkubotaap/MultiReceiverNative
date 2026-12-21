# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""PyTorch reference for the C++ neural vocoder test (torch stays out of the pytest process).

  python ralcwi_neural_reference.py <decoder.pt> <packets.bin> <inputs.f32> <expected.pcm> <valid.bin>

packets.bin: N x 36 bytes. Writes the packet_inputs (N x 4 x 321 float32) and the streaming output with the
decoder's PCM rounding (N*640 int16 followed by the call's 240-sample tail), and one byte per packet: the empirical
parity check (Layout.unpack).
"""
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vocoders" / "ralcwi_ai"))
from ralcwi_ai.layout import Layout  # noqa: E402
from ralcwi_ai.wave_model import StreamState, load_wave_model, packet_inputs, stream_packet  # noqa: E402


def to_pcm(audio):
    return np.rint(np.clip(audio, -1, 32767 / 32768) * 32768).astype(np.int16)


def main(checkpoint, packets_path, inputs_path, expected_path, valid_path):
    model, ckpt = load_wave_model(checkpoint)
    layout = Layout(ckpt["layout"])
    raw = np.fromfile(packets_path, np.uint8)
    packets = raw.reshape(-1, 36)
    state, inputs, pcm = StreamState(), [], []
    for payload in packets:
        x = packet_inputs(layout, payload[None])
        inputs.append(x.astype(np.float32))
        with torch.inference_mode():
            pcm.append(to_pcm(stream_packet(model, torch.from_numpy(x)[None], state).numpy()))
    signal, weight = (t.numpy() for t in state.tail)
    pcm.append(to_pcm(np.where(weight > 0.1, signal / np.maximum(weight, 0.1), 0.0)))
    np.concatenate(inputs).tofile(inputs_path)
    np.array([bool(layout.unpack(bytes(p))[2]) for p in packets], np.uint8).tofile(valid_path)
    np.concatenate(pcm).tofile(expected_path)


if __name__ == "__main__":
    main(*sys.argv[1:6])
