# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_repair.exe (native_ui/audio/recording_repair.cpp) against core.audio.recording_repair.repair_key_waiting_wav: a closed secret call
that waited for its key is decoded again with it; the WAV and EDU replacements, the unchanged RAW, and what is refused."""
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
CANDIDATES = [Path(os.environ["T98_AUDIO_REPAIR_EXE"])] if os.environ.get("T98_AUDIO_REPAIR_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_repair.exe", NATIVE / "build" / "audio_repair.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_repair.exe is not built")
sys.path.insert(0, str(APP))

from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket  # noqa: E402

BASE = 1_800_000_000.5
KEY = 12345


def real_payloads(count):
    root = APP.parent / "data" / "raw"
    for path in sorted(root.glob("2026-11-13/*.t98raw")):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or path.stat().st_size < 52 + 36 * count:
            continue
        data = path.read_bytes()
        if data[:8] == b"T98RAW03" and data[48] == 1 and data[49] == 0:
            return [data[52 + 36 * i:52 + 36 * (i + 1)] for i in range(count)]
    pytest.skip("no plain AMBE+2 recording with enough bursts in data/raw")


def secret_recording(root, monkeypatch, count=40, waits=True, extra=None):
    """A closed, kept secret call written as the recorder does: its bursts wait for the key ("Key required")."""
    from core.audio import recordings
    monkeypatch.setattr(recordings.uuid, "uuid4", lambda: types.SimpleNamespace(hex="0123456789abcdef0123"))
    payloads = real_payloads(count)
    recording = None
    for i, payload in enumerate(payloads):
        quality = {"csm": "200100002", "crc_ok": True, "parity_ok": True, "mode": 3, "missed": 2 if i == 9 else 0,
                   "sacch": {"MsgType": 0, "CallStat": 1, "UserCode": 5, "MakerCode": 1}, "sync": [{"parityOK": True, "M": 3, "crcOK": True, "errors": 1, "csm": "200100002", "age_ms": 12.5}],
                   "playback": {"actions": ["FORCED_MUTE"] * 4, "reason": "Key required" if waits else "Playing"}}
        quality.update(extra or {})
        packet = VoiceBurstPacket(i, 3, 1, 0, i, VOICE_FORMAT_RAW_3600, payload, quality)
        if recording is None:
            recording = recordings.CallRecording(root, packet, 351200000, BASE, 0, 0, False)
        recording.write(packet, np.zeros(640, np.int16), BASE + 0.08 * i, session_id=7, options={"noise_suppression": True})
    recording.close()
    assert recording.kept and recording.key_waited == waits
    return recording


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def run_native(recording_root, options=None, key=KEY):
    raw = next(recording_root.glob("raw/*/*.t98raw"))
    edu = next(recording_root.glob("edu/*/*.jsonl"))
    wav = next(recording_root.glob("rec/*/*.wav"))
    args = [str(EXE), str(raw), str(edu), str(wav), str(key)]
    if options is not None:
        options_file = recording_root.parent / (recording_root.name + "_options.json")
        options_file.write_text(json.dumps(options))
        args.append(str(options_file))
    done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=60)
    return json.loads(done.stdout)


def run_python(recording_root, options, key=KEY):
    from core.audio.recording_repair import repair_key_waiting_wav
    raw = next(recording_root.glob("raw/*/*.t98raw"))
    edu = next(recording_root.glob("edu/*/*.jsonl"))
    wav = next(recording_root.glob("rec/*/*.wav"))
    return repair_key_waiting_wav(raw, edu, wav, key, options)


@pytest.mark.parametrize("options", [{}, {"noise_suppression": True, "crc_concealment": True, "speaker_agc": False}, {"playback_quality_min_percent": 50, "pitch_plc": False}])
def test_a_waiting_call_is_repaired_the_same(tmp_path, monkeypatch, options):
    original = tmp_path / "original"
    secret_recording(original, monkeypatch)
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    shutil.copytree(original, python_root)
    shutil.copytree(original, native_root)
    assert run_python(python_root, options) is True
    reply = run_native(native_root, options)
    assert reply == {"ok": True, "repaired": True}, reply
    want, got, before = tree(python_root), tree(native_root), tree(original)
    assert sorted(got) == sorted(want) == sorted(before)             # no stage file is left behind
    for name in want:
        if name.endswith(".t98raw"):
            assert got[name] == before[name]                         # the RAW is never touched
        assert got[name] == want[name], name
    assert any(got[name] != before[name] for name in got if name.endswith(".wav"))
    rows = [json.loads(line) for name in got if name.endswith(".jsonl") for line in got[name].decode("utf-8").splitlines()]
    frames = [r for r in rows if r.get("type") == "frame"]
    assert frames and all(r["playback"].get("key_restored") for r in frames) and all(r["capture_playback"]["reason"] == "Key required" for r in frames)


def test_a_call_that_never_waited_is_left_alone(tmp_path, monkeypatch):
    secret_recording(tmp_path / "original", monkeypatch, count=12, waits=False)
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    shutil.copytree(tmp_path / "original", python_root)
    shutil.copytree(tmp_path / "original", native_root)
    assert run_python(python_root, {}) is False
    assert run_native(native_root, {}) == {"ok": True, "repaired": False}
    assert tree(native_root) == tree(python_root) == tree(tmp_path / "original")


def test_bad_inputs_are_refused_and_change_nothing(tmp_path, monkeypatch):
    secret_recording(tmp_path / "original", monkeypatch, count=12)
    for key in (0, 1 << 40):
        root = tmp_path / f"key{key}"
        shutil.copytree(tmp_path / "original", root)
        assert run_native(root, {}, key=key)["ok"] is False
        assert tree(root) == tree(tmp_path / "original")
    shorter = tmp_path / "shorter"                                    # a WAV that no longer matches the RAW: the timeline changed
    shutil.copytree(tmp_path / "original", shorter)
    wav = next(shorter.glob("rec/*/*.wav"))
    import wave
    with wave.open(str(wav), "wb") as short:
        short.setnchannels(1)
        short.setsampwidth(2)
        short.setframerate(8000)
        short.writeframes(bytes(1280 * 5))
    before = tree(shorter)
    reply = run_native(shorter, {})
    assert reply["ok"] is False and "timeline" in reply["error"]
    assert tree(shorter) == before                                    # nothing replaced, no stage file left behind
    with pytest.raises(ValueError, match="timeline"):
        run_python(shorter, {})
    plain = tmp_path / "plain"                                        # a RAW that is not a secret call
    shutil.copytree(tmp_path / "original", plain)
    raw = next(plain.glob("raw/*/*.t98raw"))
    data = bytearray(raw.read_bytes())
    data[48] = 1
    raw.write_bytes(bytes(data))
    assert run_native(plain, {})["ok"] is False
