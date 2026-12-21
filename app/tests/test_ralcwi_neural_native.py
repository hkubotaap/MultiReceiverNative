# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_ralcwi_neural.exe (native_ui/audio/ralcwi_layout.cpp + ralcwi_neural.cpp, onnxruntime C API) against the
PyTorch wave vocoder v6.

The reference (app/tools/ralcwi_neural_reference.py) is ralcwi_ai: Layout.unpack for the parity check,
wave_model.packet_inputs for the network's inputs and stream_packet with the decoder's PCM rounding for the output.
The features must be identical; the PCM differs only by float rounding, so int16 samples may differ by one step.
"""
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
NATIVE = ROOT / "native_ui"
CANDIDATES = [Path(os.environ["T98_RALCWI_NEURAL_EXE"])] if os.environ.get("T98_RALCWI_NEURAL_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_ralcwi_neural.exe", NATIVE / "build" / "audio_ralcwi_neural.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
MODEL_DIR = ROOT / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6"
CHECKPOINT = MODEL_DIR / "decoder.pt"
ONNX = MODEL_DIR / "ralcwi_packet.onnx"
LAYOUT = MODEL_DIR / "ralcwi_layout.json"
RUNTIME = next(iter((ROOT / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi").glob("onnxruntime.dll")), None)
pytestmark = pytest.mark.skipif(
    EXE is None or RUNTIME is None or not CHECKPOINT.is_file() or not ONNX.is_file() or not LAYOUT.is_file(),
    reason="audio_ralcwi_neural.exe, onnxruntime, the v6 checkpoint or its export (app/tools/export_ralcwi_onnx.py) is missing")


def reference(tmp_path, packets):
    """The PyTorch reference runs in the bundled Python (torch must not enter the pytest process)."""
    packets_file = tmp_path / "packets.bin"
    packets_file.write_bytes(b"".join(bytes(p) for p in packets))
    files = [tmp_path / name for name in ("ref_inputs.f32", "expected.pcm", "ref_valid.bin")]
    done = subprocess.run([str(ROOT / "python" / "python.exe"), "-I", str(APP / "tools" / "ralcwi_neural_reference.py"),
                           str(CHECKPOINT), str(packets_file), *map(str, files)], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    return packets_file, np.fromfile(files[0], np.float32), np.fromfile(files[1], np.int16), np.fromfile(files[2], np.uint8)


def compare(tmp_path, packets):
    packets_file, inputs, expected, valid = reference(tmp_path, packets)
    out, features, flags = tmp_path / "out.pcm", tmp_path / "features.f32", tmp_path / "valid.bin"
    done = subprocess.run([str(EXE), str(RUNTIME), str(ONNX), str(LAYOUT), str(packets_file), str(out), str(features), str(flags)],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert np.array_equal(np.fromfile(features, np.float32), inputs)
    assert np.array_equal(np.fromfile(flags, np.uint8), valid)
    actual = np.fromfile(out, np.int16)
    assert len(actual) == len(expected) == len(packets) * 640 + 240
    difference = np.abs(actual.astype(np.int32) - expected.astype(np.int32))
    assert difference.max() <= 1
    assert np.count_nonzero(difference) < len(expected) * 0.01
    return valid


def recorded_packets(count):
    recordings = sorted((ROOT / "data" / "raw").glob("2026-11-15/*_ralcwi.t98raw"), key=lambda p: -p.stat().st_size)
    if not recordings:
        pytest.skip("no RALCWI recording in data/raw")
    data = recordings[0].read_bytes()
    assert data[:8] == b"T98RAW03" and (len(data) - 52) % 36 == 0
    return [np.frombuffer(data[i:i + 36], np.uint8).copy() for i in range(52, min(len(data), 52 + 36 * count), 36)]


def test_random_packets(tmp_path):
    rng = np.random.default_rng(7)
    valid = compare(tmp_path, [rng.integers(0, 256, 36, dtype=np.uint8) for _ in range(60)])
    assert not valid.any()          # random bytes fail the 96-row parity check


def test_recorded_call(tmp_path):
    valid = compare(tmp_path, recorded_packets(150))
    assert valid.any()              # a real call has packets that pass the parity check


def test_corrupted_packets_follow_the_python_check(tmp_path):
    """One flipped bit per packet: the C++ check must agree with the Python one packet by packet (compare() asserts it)."""
    packets = recorded_packets(40)
    flipped = [p.copy() for p in packets]
    for i, p in enumerate(flipped):
        p[i % 36] ^= 1 << (i % 8)
    valid = compare(tmp_path, packets + flipped)
    assert valid[:40].sum() > valid[40:].sum()
