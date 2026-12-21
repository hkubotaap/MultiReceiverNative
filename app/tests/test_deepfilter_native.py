# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_deepfilter.exe (native_ui/audio/deepfilter.cpp) against core.audio.deepfilter.DeepFilter: levelling, the 30 ms delay bookkeeping, flush."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_deepfilter.exe", NATIVE / "build" / "audio_deepfilter.exe") if p.is_file()), None)
DLL = APP.parent / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
pytestmark = pytest.mark.skipif(EXE is None or not DLL.is_file(), reason="audio_deepfilter.exe or onnxruntime.dll is missing")
sys.path.insert(0, str(APP))

from core.audio import deepfilter  # noqa: E402


def signal(rng, seconds, level):
    t = np.arange(int(48000 * seconds)) / 48000
    voice = sum(np.sin(2 * np.pi * f * t + rng.uniform(0, 6)) / (i + 1) for i, f in enumerate((140, 280, 420, 700, 1500, 2800)))
    voice = voice * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))   # syllable-like envelope
    noise = rng.normal(0, 0.15, len(t))
    return np.clip((voice * 0.5 + noise) * level, -32768, 32767).astype("<i2")


def scenario(seed):
    rng = np.random.default_rng(seed)
    steps = []
    pieces = []
    for _ in range(int(rng.integers(3, 7))):
        level = float(rng.choice([30, 300, 3000, 12000, 30000]))
        audio = signal(rng, float(rng.uniform(0.2, 0.9)), level)
        if rng.random() < .2:
            audio = np.zeros_like(audio)
        cut = 0
        while cut < len(audio):
            size = int(rng.choice([3840, 3840, 3840, 1000, 4800, 77]))
            pieces.append(audio[cut:cut + size].tobytes())
            cut += size
        if rng.random() < .5:
            pieces.append(None)   # a flush: the speaker went idle
    for piece in pieces:
        steps.append({"flush": True} if piece is None else {"pcm": piece.hex()})
    return steps


@pytest.mark.skipif(not deepfilter.available(), reason="DeepFilterNet is not available")
@pytest.mark.parametrize("seed", range(6))
def test_deepfilter_follows_the_python(seed):
    steps = scenario(seed)
    reference = deepfilter.DeepFilter()
    expected = [reference.flush() if "flush" in step else reference.process(bytes.fromhex(step["pcm"])) for step in steps]
    request = {"dll": str(DLL), "model": deepfilter.MODEL_PATH, "steps": steps}
    done = subprocess.run([str(EXE)], input=json.dumps(request), capture_output=True, text=True, check=True)
    reply = json.loads(done.stdout)
    assert reply["ok"], reply
    actual = [bytes.fromhex(h) for h in reply["out"]]
    assert [len(a) for a in actual] == [len(e) for e in expected]
    worst = max(int(np.max(np.abs(np.frombuffer(a, "<i2").astype(int) - np.frombuffer(e, "<i2").astype(int)), initial=0)) for a, e in zip(actual, expected))
    assert worst <= 2, worst
    assert any(np.any(np.frombuffer(e, "<i2")) for e in expected)
