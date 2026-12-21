# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare native_ui's voicefixer_tool.exe with voicefixer.base.VoiceFixer.restore_inmem on speech from a real recording (run with the bundled Python,
which has voicefixer and torch; tests/test_voicefixer_native.py calls it).  Prints one JSON line: backend, seconds, error rms and max, restored rms.

  python app/tools/check_voicefixer_native.py cpu|gpu [seconds]
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
sys.path.insert(0, str(APP))
EXE = next((p for p in (ROOT / "native_ui" / "bin" / "voicefixer_tool.exe", ROOT / "native_ui" / "build" / "voicefixer_tool.exe") if p.is_file()), None)
MODELS = ROOT / "vocoders" / "voicefixer"


def speech(seconds):
    import librosa
    import post_decode
    from core.audio.offline_render import load_edu_rows, render
    for raw in sorted((ROOT / "data" / "raw").glob("2026-12-1*/*.t98raw"), reverse=True):
        if raw.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or not 52 + 36 * 60 <= raw.stat().st_size <= 52 + 36 * 120:
            continue
        head = raw.read_bytes()[:64]
        if head[:8] != b"T98RAW03" or head[49] != 0 or head[48] == 1:
            continue
        _freq, frames, _csm, _secret = post_decode.read_raw(str(raw))
        base = raw.stem
        edu = raw.parents[2] / "edu" / f"{base[0:4]}-{base[4:6]}-{base[6:8]}" / (base + ".jsonl")
        rows = load_edu_rows(str(edu)) if edu.is_file() else None
        try:
            pcm8, _pcm48 = render(frames, rows, 0, {"listen_preserve_audio": True, "speaker_agc": False}, None)
        except Exception:
            continue
        if np.abs(pcm8).max() > 500:
            wav = librosa.resample(pcm8.astype(np.float32) / 32768.0, orig_sr=8000, target_sr=44100)
            return np.ascontiguousarray(wav[:int(44100 * seconds)], dtype=np.float32)
    return None


def main():
    gpu = sys.argv[1] == "gpu"
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 4.0
    from voicefixer import VoiceFixer
    wav = speech(seconds)
    if wav is None:
        print(json.dumps({"ok": False, "error": "no speech recording"}))
        return
    with tempfile.TemporaryDirectory() as tmp:
        source, result = Path(tmp) / "in.f32", Path(tmp) / "out.f32"
        wav.tofile(source)
        cpu_runtime = ROOT / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
        done = subprocess.run([str(EXE)], input=json.dumps({"dir": str(MODELS), "cpu_runtime": str(cpu_runtime), "gpu": gpu, "in": str(source), "out": str(result)}).encode("utf-8"), capture_output=True, timeout=900)
        reply = json.loads(done.stdout.decode("utf-8"))
        if not reply["ok"]:
            print(json.dumps(reply))
            return
        got = np.fromfile(result, dtype="<f4")
    want = np.asarray(VoiceFixer().restore_inmem(wav.copy(), cuda=False, mode=0)).reshape(-1)
    if got.shape != want.shape:
        print(json.dumps({"ok": False, "error": f"shape {got.shape} vs {want.shape}"}))
        return
    error = got - want
    print(json.dumps({"ok": True, "backend": reply["backend"], "seconds": reply["seconds"], "restored_rms": float(np.sqrt(np.mean(want ** 2))),
                      "error_rms": float(np.sqrt(np.mean(error ** 2))), "error_max": float(np.abs(error).max())}))


if __name__ == "__main__":
    main()
