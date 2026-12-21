# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's audio_recording.exe (audio/call_recording.cpp) against core.audio.recordings.CallRecording: the raw / edu / wav files and their publication, byte for byte."""
import json
from pathlib import Path
import random
import subprocess
import sys
import types

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_recording.exe", NATIVE / "build" / "audio_recording.exe", NATIVE / "build" / "Release" / "audio_recording.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_recording.exe is not built")
sys.path.insert(0, str(APP))

from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket

BASE = 1_800_000_000.123456   # 2027-01-15 (local time of the machine)


def random_quality(rng, codec):
    q = {}
    if codec != "ambe2" or rng.random() < .1:
        q["codec"] = codec
    if rng.random() < .8:
        q["csm"] = rng.choice(["200100002", "200512345", "", 5, "日本語のCSM12345678901234"])
    if rng.random() < .7:
        q["mode"] = rng.choice([3, 3, 2, 0])
    if rng.random() < .8:
        q["crc_ok"] = rng.random() < .8
    if rng.random() < .8:
        q["parity_ok"] = rng.random() < .85
    if rng.random() < .6:
        q["missed"] = rng.choice([0, 1, 3, "2", 2.5, None, True])
    if rng.random() < .7:
        q["sacch"] = {k: v for k, v in dict(UserCode=rng.choice([12, 34, None, "7"]), MakerCode=rng.choice([1, None]), CallStat=rng.choice([0, 1, None]),
                                           MsgType=rng.choice([0, 1, 2, 5])).items() if rng.random() < .8}
    if rng.random() < .3:
        q["sync"] = [{"parityOK": rng.random() < .8, "M": 3, "crcOK": rng.random() < .6, "errors": rng.choice([0, 1, 3]), "csm": "200100002", "age_ms": 12.5,
                      "lookback": rng.random() < .3, "extra": 1} for _ in range(rng.randrange(0, 11))]
    if rng.random() < .15:
        q["soft_fec"] = {"blocks": "00" * 36, "errors": [[0, 1]] * 4}
    if rng.random() < .1:
        q["soft_bits"] = "01" * 288
    if rng.random() < .2:
        q["frame_rx_hex"] = rng.choice(["ab" * 48, "zz" * 48, "ab" * 40])
        q["frame_dw_hex"] = "CD" * 48
    if rng.random() < .3:
        q["playback"] = {"actions": ["VOICE"] * 4, "reason": rng.choice(["Playing", "Key required", "Call state pending"]), "n": 1.5}
    if rng.random() < .1:
        q["recovered"] = True
    if rng.random() < .1:
        q["polarity_inverted"] = True
    return q


def scenario(rng):
    codec = rng.choice(["ambe2", "ambe2", "ambe2", "tokuder"])
    steps, now = [], BASE
    for i in range(rng.randrange(1, 14)):
        now += rng.choice([0.02, 0.08, 0.08, 0.5])
        packet = VoiceBurstPacket(i, 5, rng.choice([0, 1]), 0, i, VOICE_FORMAT_RAW_3600, bytes(rng.randrange(256) for _ in range(36)), random_quality(rng, codec))
        steps.append(dict(packet=packet, pcm=np.array([rng.randrange(-32768, 32768) for _ in range(rng.choice([0, 160, 640, 640]))], np.int16), now=now,
                          key=rng.choice([0, 0, 12345, 40000, 32768 + 5]), session_id=rng.choice([None, 3]), options=rng.choice([None, {"a": 1}]), confirmed=rng.random() < .85))
    return steps


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("seed", range(60))
def test_recordings_are_the_same_files(tmp_path, monkeypatch, seed):
    from core.audio import recordings
    rng = random.Random(seed)
    steps = scenario(rng)
    policy = dict(min_seconds=rng.choice([0, 0, 0.5, 1.0, 0.1, 2.5]), min_crc=rng.choice([0, 0, 50, 90]), frame_bits=rng.random() < .3)
    discard = rng.random() < .15
    frequency = rng.choice([351200000, 351206250])
    suffix = "0123456789ab"
    monkeypatch.setattr(recordings.uuid, "uuid4", lambda: types.SimpleNamespace(hex=suffix + "cdef0123"))
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    python_root.mkdir()
    native_root.mkdir()
    first = steps[0]
    recording = recordings.CallRecording(python_root, first["packet"], frequency, first["now"], policy["min_seconds"], policy["min_crc"], policy["frame_bits"])
    for step in steps:
        recording.write(step["packet"], step["pcm"], step["now"], key=step["key"], session_id=step["session_id"], options=step["options"], control_confirmed=step["confirmed"])
    recording.close(discard)
    request = dict(data_dir=str(native_root), frequency=frequency, start=first["now"], id_suffix=suffix, policy=policy, discard=discard,
                   steps=[dict(packet=s["packet"].encode().hex(), pcm=s["pcm"].tobytes().hex(), now=s["now"], key=s["key"], session_id=s["session_id"], options=s["options"], confirmed=s["confirmed"]) for s in steps])
    reply = json.loads(subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60).stdout.decode("utf-8"))
    assert reply["ok"], reply
    want, got = tree(python_root), tree(native_root)
    assert sorted(got) == sorted(want), (seed, sorted(got), sorted(want))
    for name in want:
        assert got[name] == want[name], (seed, name)
    result = reply["result"]
    assert (result["kept"], result["frames"], result["samples"], result["user_code"]) == (recording.kept, recording.frames, recording.samples_written, recording.user_code)


MANAGER = next((p for p in (NATIVE / "bin" / "audio_recording_manager.exe", NATIVE / "build" / "audio_recording_manager.exe", NATIVE / "build" / "Release" / "audio_recording_manager.exe") if p.is_file()), None)


def manager_scenario(rng):
    items, now = [], BASE
    csm = {c: rng.choice(["200100002", "200512345"]) for c in range(1, 5)}
    for i in range(rng.randrange(10, 60)):
        now += rng.choice([0.02, 0.08, 0.08, 0.3, 1.0, 2.5, 3.0])
        channel = rng.choice([1, 1, 2, 3, 4])
        if rng.random() < .1:
            csm[channel] = rng.choice(["200100002", "200512345", "200999999"])
        quality = {"csm": csm[channel], "crc_ok": rng.random() < .9, "parity_ok": rng.random() < .9, "mode": 3,
                   "sacch": {"UserCode": rng.choice([12, 12, 12, 34]), "MsgType": rng.choice([0, 0, 1, 2])}}
        if rng.random() < .2:
            quality.pop("csm")
        packet = VoiceBurstPacket(i, channel, 0, 0, i, VOICE_FORMAT_RAW_3600, bytes(rng.randrange(256) for _ in range(36)), quality)
        options = {"recording": rng.random() < .93, "data_dir": "@DIR@", "frequencies": {str(c): 351200000 + 6250 * c for c in range(1, 5)}, "max_recordings": rng.choice([0, 0, 1, 2, 3]),
                   "min_recording_seconds": rng.choice([0, 0, 0.3, 1.0]), "record_crc_min_percent": rng.choice([0, 0, 60]), "record_frame_bits": rng.random() < .2}
        items.append(dict(packet=packet, pcm=np.array([rng.randrange(-3000, 3000) for _ in range(640)], np.int16), options=options, now=now, key=0, session_id=None))
    return items


@pytest.mark.skipif(MANAGER is None, reason="audio_recording_manager.exe is not built")
@pytest.mark.parametrize("seed", range(40))
def test_the_recording_policy_follows_the_worker(tmp_path, monkeypatch, seed):
    from core.audio import recordings
    rng = random.Random(seed)
    items = manager_scenario(rng)
    counter = {"n": 0}

    def next_hex():
        counter["n"] += 1
        return f"{counter['n']:012x}"

    monkeypatch.setattr(recordings.uuid, "uuid4", lambda: types.SimpleNamespace(hex=next_hex() + "00000000"))
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    python_root.mkdir()
    native_root.mkdir()
    errors = []
    worker = recordings.RecordingWorker(errors.append)
    for item in items:
        options = {**item["options"], "data_dir": str(python_root)}
        worker.submit(item["packet"], item["pcm"], options, item["now"], key=item["key"], session_id=item["session_id"])
    worker.close()
    suffixes = [f"{n:012x}" for n in range(1, 400)]
    request = dict(data_dir=str(native_root), suffixes=suffixes,
                   items=[dict(packet=i["packet"].encode().hex(), pcm=i["pcm"].tobytes().hex(), options={**i["options"], "data_dir": str(native_root)}, now=i["now"], key=i["key"], session_id=i["session_id"]) for i in items])
    reply = json.loads(subprocess.run([str(MANAGER)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60).stdout.decode("utf-8"))
    assert reply["ok"], reply
    assert not errors, errors
    want, got = tree(python_root), tree(native_root)
    assert sorted(got) == sorted(want), (seed, sorted(got), sorted(want))
    for name in want:
        assert got[name] == want[name], (seed, name)
