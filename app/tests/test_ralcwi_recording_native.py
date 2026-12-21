# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_recording.exe on RALCWI calls (native_ui/audio/call_recording.cpp + ralcwi_playback.cpp) against core.audio.recordings.CallRecording
with the neural worker: the raw and EDU files are the same text, the WAV differs by float rounding only (one step)."""
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
NATIVE = ROOT / "native_ui"
CANDIDATES = [Path(os.environ["T98_AUDIO_RECORDING_EXE"])] if os.environ.get("T98_AUDIO_RECORDING_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_recording.exe", NATIVE / "build" / "audio_recording.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
MODEL_DIR = ROOT / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6"
LIVE_ENV = {**os.environ, "DCR_RALCWI_AI_LIVE": "1"}   # conftest.py turns the neural live path off for the test process
pytestmark = pytest.mark.skipif(
    EXE is None or not all((MODEL_DIR / name).is_file() for name in ("decoder.pt", "ralcwi_packet.onnx", "ralcwi_layout.json"))
    or not (ROOT / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll").is_file(),
    reason="audio_recording.exe or the v6 export (app/tools/export_ralcwi_onnx.py) is missing")

sys_path = str(APP)
import sys  # noqa: E402
sys.path.insert(0, sys_path)
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket  # noqa: E402

BASE = 1_800_000_000.123456


def recorded_payloads(count):
    recordings = sorted((ROOT / "data" / "raw").glob("2026-11-15/*_ralcwi.t98raw"), key=lambda p: -p.stat().st_size)
    if not recordings:
        pytest.skip("no RALCWI recording in data/raw")
    data = recordings[0].read_bytes()
    return [data[i:i + 36] for i in range(52, min(len(data), 52 + 36 * count), 36)]


def call_steps(payloads):
    steps, now = [], BASE
    for i, payload in enumerate(payloads):
        now += 0.08
        quality = {"codec": "ralcwi", "csm": "200100002", "crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0,
                   "sacch": {"MsgType": 1, "CallStat": 0, "UserCode": 12, "MakerCode": 1}}
        if i == 12:
            quality["missed"] = 2                   # two packets lost before this one
        if i == 20:
            quality["mode"] = 0                     # a data frame: muted, the decoder is dropped
        if i == 30:
            quality["missed"] = 1.5                 # an invalid gap value
        if i == 35:
            quality["crc_ok"] = False               # the control frame is not trusted
        if i % 9 == 4:
            payload = bytes(b ^ (0x10 if j == 5 else 0) for j, b in enumerate(payload))   # damaged: corrected or concealed
        packet = VoiceBurstPacket(i, 5, 0, 0, i, VOICE_FORMAT_RAW_3600, payload, quality)
        steps.append(dict(packet=packet.encode().hex(), pcm="00" * 1280, now=now, key=0, session_id=None, options={"ralcwi_decode": True}, confirmed=True))
    return steps


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def run_both(tmp_path, steps, policy):
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    python_root.mkdir()
    native_root.mkdir()
    request = dict(frequency=351200000, id_suffix="0123456789ab", policy=dict(min_seconds=0, min_crc=0, frame_bits=False, **policy), discard=False, steps=steps)
    reference_request = tmp_path / "request.json"
    reference_request.write_text(json.dumps({**request, "data_dir": str(python_root)}))
    done = subprocess.run([str(ROOT / "python" / "python.exe"), "-I", str(APP / "tools" / "ralcwi_recording_reference.py"), str(reference_request), str(tmp_path / "result.json")],
                          capture_output=True, text=True, encoding="utf-8", timeout=300, env=LIVE_ENV)
    assert done.returncode == 0, done.stderr
    reply = subprocess.run([str(EXE)], input=json.dumps({**request, "data_dir": str(native_root), "repo_root": str(ROOT), "start": BASE}).encode("utf-8"),
                           capture_output=True, timeout=180, env=LIVE_ENV)
    reply = json.loads(reply.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return tree(python_root), tree(native_root), json.loads((tmp_path / "result.json").read_text()), reply["result"]


def wav_samples(data):
    assert data[:4] == b"RIFF" and data[36:40] == b"data"
    return np.frombuffer(data[44:], np.int16)


def test_a_decoded_ralcwi_call_is_recorded_the_same(tmp_path):
    want, got, expected, actual = run_both(tmp_path, call_steps(recorded_payloads(60)), dict(ralcwi_decode=True))
    assert sorted(got) == sorted(want)
    assert any(name.endswith("_ralcwi.t98raw") for name in got) and any(name.endswith("_live.wav") for name in got)
    for name in want:
        if name.endswith(".wav"):
            assert got[name][:44] == want[name][:44]
            a, b = wav_samples(got[name]), wav_samples(want[name])
            assert len(a) == len(b)
            assert np.abs(a.astype(np.int32) - b.astype(np.int32)).max() <= 1
        else:
            assert got[name] == want[name], name
    assert actual == expected


def test_a_ralcwi_call_without_decoding_has_no_wav(tmp_path):
    want, got, expected, actual = run_both(tmp_path, call_steps(recorded_payloads(20)), dict(ralcwi_decode=False, ralcwi_audio=False))
    assert sorted(got) == sorted(want)
    assert not any(name.endswith(".wav") for name in got)
    for name in want:
        assert got[name] == want[name], name
    assert actual == expected
