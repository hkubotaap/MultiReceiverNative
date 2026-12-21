# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's voicefixer_tool.exe (voicefixer/voicefixer.cpp: STFT, mel, the two ONNX networks, trimming) against voicefixer's restore_inmem on speech from a real recording.
The Python side needs voicefixer and torch, which only the bundled Python has: app/tools/check_voicefixer_native.py runs there."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / "python" / "python.exe"
MODELS = ROOT / "vocoders" / "voicefixer"
EXE = next((p for p in (ROOT / "native_ui" / "bin" / "voicefixer_tool.exe", ROOT / "native_ui" / "build" / "voicefixer_tool.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or not PYTHON.is_file() or not (MODELS / "voicefixer_unet.onnx").is_file(), reason="voicefixer_tool.exe, the bundled Python or the exported VoiceFixer models are missing")


@pytest.mark.parametrize("mode", ["cpu", "gpu"])
def test_the_restored_audio_follows_the_python(mode):
    done = subprocess.run([str(PYTHON), "-B", str(ROOT / "app" / "tools" / "check_voicefixer_native.py"), mode, "4"], capture_output=True, timeout=1800)
    lines = [line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.startswith("{")]
    assert lines, done.stderr.decode("utf-8", "replace")[-600:]
    reply = json.loads(lines[-1])
    assert reply["ok"], reply
    if mode == "gpu" and "GPU" not in reply["backend"]:
        pytest.skip("DirectML is not available here: " + reply["backend"])
    print(reply)
    assert reply["restored_rms"] > 0.005
    assert reply["error_rms"] < (0.01 if mode == "cpu" else 0.05) * reply["restored_rms"], reply
