# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_listen.exe (native_ui/audio/listen_enhancer.cpp) against core.audio.listening_enhance.ListenEnhancer (native chain)."""
import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_listen.exe", NATIVE / "build" / "audio_listen.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_listen.exe is not built")
sys.path.insert(0, str(APP))


def random_values(rng):
    values = {}
    for name, (low, high, _) in __import__("core.audio.listening_enhance", fromlist=["x"]).LISTEN_RANGES.items():
        if not name.startswith("listen_") or rng.random() < .35:
            continue
        values[name] = rng.choice([low, high, rng.randrange(low, high + 1), rng.uniform(low - 5, high + 5), "x", None, True, 1e308 if rng.random() < .1 else 3])
    return values


@pytest.mark.parametrize("seed", range(30))
def test_the_listening_chain_follows_the_python(seed):
    from core.audio.listening_enhance import ListenEnhancer
    rng = random.Random(seed)
    python = ListenEnhancer(48000, native=True)
    steps, want = [], []
    for _ in range(rng.randrange(6, 16)):
        step = {}
        if rng.random() < .3 or not steps:
            step["values"] = random_values(rng)
            python.configure(step["values"])
        if rng.random() < .1:
            step["reset"] = True
            python.reset()
        if rng.random() < .9:
            n = rng.choice([3840, 3840, 7680, 160, 1, 480])
            scale = rng.choice([30, 3000, 20000])
            pcm = np.array([int(rng.gauss(0, scale)) for _ in range(n)], np.int64).clip(-32768, 32767).astype("<i2").tobytes()
            step["pcm"] = pcm.hex()
            want.append(python.process(pcm).hex())
        else:
            want.append(None)
        steps.append(step)
    reply = json.loads(subprocess.run([str(EXE)], input=json.dumps(dict(steps=steps)).encode("utf-8"), capture_output=True, timeout=60).stdout)
    assert reply["ok"], reply
    assert reply["out"] == want
