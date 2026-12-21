# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_ralcwi_call.exe (native_ui/audio/ralcwi_neural_call.cpp) against ralcwi_ai.WaveDecoder (the neural worker's call flow).

Gaps, lost packets, packets that fail the parity check, a call's first-packet silence and its held tail all go
through the same steps in both; the PCM may differ by one step (float rounding), the rest must be identical.
"""
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
NATIVE = ROOT / "native_ui"
CANDIDATES = [Path(os.environ["T98_RALCWI_CALL_EXE"])] if os.environ.get("T98_RALCWI_CALL_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_ralcwi_call.exe", NATIVE / "build" / "audio_ralcwi_call.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
MODEL_DIR = ROOT / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6"
CHECKPOINT, ONNX, LAYOUT = MODEL_DIR / "decoder.pt", MODEL_DIR / "ralcwi_packet.onnx", MODEL_DIR / "ralcwi_layout.json"
RUNTIME = next(iter((ROOT / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi").glob("onnxruntime.dll")), None)
pytestmark = pytest.mark.skipif(
    EXE is None or RUNTIME is None or not (CHECKPOINT.is_file() and ONNX.is_file() and LAYOUT.is_file()),
    reason="audio_ralcwi_call.exe, onnxruntime or the v6 export (app/tools/export_ralcwi_onnx.py) is missing")


def recorded_packets(count):
    recordings = sorted((ROOT / "data" / "raw").glob("2026-11-15/*_ralcwi.t98raw"), key=lambda p: -p.stat().st_size)
    if not recordings:
        pytest.skip("no RALCWI recording in data/raw")
    data = recordings[0].read_bytes()
    return [data[i:i + 36] for i in range(52, min(len(data), 52 + 36 * count), 36)]


def flip(payload, bits):
    value = bytearray(payload)
    for bit in bits:
        value[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(value)


def run_both(tmp_path, steps, live=None):
    steps_file, reference = tmp_path / "steps.json", tmp_path / "reference.json"
    request = dict(steps=steps)
    if live is not None:
        request["live"] = live
    steps_file.write_text(json.dumps(request))
    done = subprocess.run([str(ROOT / "python" / "python.exe"), "-I", str(APP / "tools" / "ralcwi_call_reference.py"),
                           str(CHECKPOINT), str(steps_file), str(reference)], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    done = subprocess.run([str(EXE), str(RUNTIME), str(ONNX), str(LAYOUT)], input=steps_file.read_text(), capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(reference.read_text())["out"], json.loads(done.stdout)["out"]


def assert_same(expected, actual):
    assert len(expected) == len(actual)
    for want, got in zip(expected, actual):
        assert got["actions"] == want["actions"]
        assert got["stats"] == want["stats"]
        assert got.get("corrected") == want.get("corrected")
        assert len(got["pcm"]) == len(want["pcm"])
        if want["pcm"]:
            assert np.abs(np.array(got["pcm"], np.int32) - np.array(want["pcm"], np.int32)).max() <= 1


def hex_step(payload, missed=0):
    return dict(payload_hex=None if payload is None else payload.hex(), missed=missed)


def test_call_flow(tmp_path):
    packets = recorded_packets(60)
    steps = [hex_step(p) for p in packets[:20]]
    steps += [hex_step(None)]                              # one lost packet
    steps += [hex_step(packets[20], missed=3)]             # a gap of three, then a valid packet
    steps += [hex_step(flip(packets[21], (3, 50, 101, 150, 200, 260)))]             # fails the parity check
    steps += [hex_step(p) for p in packets[22:30]]
    steps += [dict(finish=True)]                           # the call's held tail
    steps += [dict(finish=True)]                           # nothing held any more
    steps += [hex_step(p, missed=25 if i == 0 else 0) for i, p in enumerate(packets[30:40])]
    steps += [dict(finish=True)]
    expected, actual = run_both(tmp_path, steps)
    assert_same(expected, actual)
    assert any(step["stats"]["check_failed"] for step in actual)
    assert actual[-1]["stats"]["lost"] == 1 + 3 + 25


def test_missed_out_of_range_is_rejected(tmp_path):
    steps_file = tmp_path / "steps.json"
    steps_file.write_text(json.dumps(dict(steps=[hex_step(recorded_packets(1)[0], missed=26)])))
    done = subprocess.run([str(EXE), str(RUNTIME), str(ONNX), str(LAYOUT)], input=steps_file.read_text(), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 1 and json.loads(done.stdout)["ok"] is False


def noisy(packets, rng, kinds):
    """Packets with 0, 1 or 2 flipped bits (correctable), several (not), and a few lost."""
    steps = []
    for i, payload in enumerate(packets):
        kind = kinds[i % len(kinds)]
        if kind == "lost":
            steps.append(hex_step(None, missed=int(rng.integers(0, 3))))
            continue
        bits = [] if kind == "clean" else list(rng.choice(288, {"one": 1, "two": 2, "many": 7}[kind], replace=False))
        steps.append(hex_step(flip(payload, bits), missed=int(rng.integers(0, 2)) if i % 11 == 0 else 0))
    return steps


def test_live_front_correction_and_gate(tmp_path):
    """The receiver's 1-2 bit correction and the silence gate around the call, on a long real call with damaged packets."""
    rng = np.random.default_rng(3)
    packets = recorded_packets(220)
    steps = noisy(packets, rng, ["clean", "clean", "one", "clean", "two", "clean", "many", "clean", "lost", "clean"])
    steps.append(dict(finish=True))
    expected, actual = run_both(tmp_path, steps, live=dict(fec=True, soft=False, gate=True))
    assert_same(expected, actual)
    corrected, corrected_bits = actual[-1]["corrected"]
    assert corrected > 10 and corrected_bits >= corrected


def test_live_without_fec_and_gate(tmp_path):
    rng = np.random.default_rng(4)
    steps = noisy(recorded_packets(60), rng, ["clean", "one", "clean", "lost"])
    expected, actual = run_both(tmp_path, steps, live=dict(fec=False, soft=False, gate=False))
    assert_same(expected, actual)
    assert actual[-1]["corrected"] == [0, 0]


def test_live_soft_correction(tmp_path):
    """Chase decoding with soft values: reliabilities are multiples of 1/8, positive = bit 0 (a few contradict the hard bit)."""
    rng = np.random.default_rng(5)
    steps = []
    for i, payload in enumerate(recorded_packets(80)):
        bits = list(rng.choice(288, 2 + i % 3, replace=False)) if i % 2 else []
        damaged = flip(payload, bits)
        hard = np.unpackbits(np.frombuffer(damaged, np.uint8))
        magnitude = rng.integers(1, 120, 288) / 8.0
        magnitude[bits] = rng.integers(0, 12, len(bits)) / 8.0          # the damaged bits tend to be unreliable
        sign = np.where(hard == 1, -1.0, 1.0)
        contradict = rng.random(288) < 0.02
        step = hex_step(damaged)
        step["soft"] = (np.where(contradict, -sign, sign) * magnitude).tolist()
        steps.append(step)
    expected, actual = run_both(tmp_path, steps, live=dict(fec=True, soft=True, gate=True))
    assert_same(expected, actual)
    assert actual[-1]["corrected"][0] > 5
