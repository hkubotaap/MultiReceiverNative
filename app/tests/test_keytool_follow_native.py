# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_follow.exe (keytool/listening_follow.cpp) against core.audio.listening_agc.ListeningAgc on rendered speech, chunk by chunk."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_follow.exe", NATIVE / "build" / "keytool_follow.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_follow.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

from core.audio.listening_agc import ListeningAgc  # noqa: E402


def speechlike(seconds, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(int(48000 * seconds)) / 48000
    envelope = np.clip(np.sin(2 * np.pi * 1.7 * t) * 3, 0, 1) * (0.2 + 0.8 * np.abs(np.sin(2 * np.pi * 0.31 * t)))
    tone = np.sin(2 * np.pi * 140 * t) + 0.5 * np.sin(2 * np.pi * 700 * t) + 0.1 * rng.standard_normal(len(t))
    return np.clip(tone * envelope * 9000 * (1 + (seed % 3)), -32768, 32767).astype("<i2")


@pytest.mark.parametrize("seed", range(4))
def test_the_follower_matches_the_python_chunk_by_chunk(seed, tmp_path):
    pcm = speechlike(6 + seed, seed)
    source, result = tmp_path / "in.pcm", tmp_path / "out.pcm"
    pcm.tofile(source)
    chunks = [3840 * 2, 3840 * 25] + [3840 * 25] * 20
    total, cut = 0, []
    for c in chunks:
        c = min(c, len(pcm) - total)
        if c <= 0:
            break
        cut.append(c)
        total += c
    if total < len(pcm):
        cut.append(len(pcm) - total)
    done = subprocess.run([str(EXE)], input=json.dumps(dict({"in": str(source), "out": str(result), "chunks": cut})).encode(), capture_output=True, timeout=60)
    assert json.loads(done.stdout)["ok"], done.stdout
    got = np.fromfile(result, dtype="<i2")
    agc, want, at = ListeningAgc(48000), [], 0
    for c in cut:
        want.append(agc.process(pcm[at:at + c]))
        at += c
    want = np.concatenate(want)
    assert len(got) == len(want)
    assert int(np.abs(got.astype(int) - want.astype(int)).max()) <= 1
    assert not np.array_equal(got, pcm)
