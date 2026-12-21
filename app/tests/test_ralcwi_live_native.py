# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_ralcwi_live.exe (native_ui/audio/ralcwi_playback.cpp) against core.audio.ralcwi_receiver.LiveRalcwi with the neural worker.

The live path: a call's life (new call after 2 s, on a mode, station or user change), the privacy, data and identity
boundaries, the receiver's correction, the neural vocoder and the speech AGC. Reasons, actions and lengths must be identical;
the PCM differs by float rounding only (one step without the AGC, a few steps with it: the AGC boosts that difference).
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
CANDIDATES = [Path(os.environ["T98_RALCWI_LIVE_EXE"])] if os.environ.get("T98_RALCWI_LIVE_EXE") else []
CANDIDATES += [NATIVE / "bin" / "audio_ralcwi_live.exe", NATIVE / "build" / "audio_ralcwi_live.exe"]
EXE = next((p for p in CANDIDATES if p.is_file()), None)
MODEL_DIR = ROOT / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6"
RUNTIME = ROOT / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll"
LIVE_ENV = {**os.environ, "DCR_RALCWI_AI_LIVE": "1"}   # conftest.py turns the neural live path off for the test process
pytestmark = pytest.mark.skipif(
    EXE is None or not RUNTIME.is_file() or not (MODEL_DIR / "decoder.pt").is_file() or not (MODEL_DIR / "ralcwi_packet.onnx").is_file()
    or not (MODEL_DIR / "ralcwi_layout.json").is_file(),
    reason="audio_ralcwi_live.exe, onnxruntime or the v6 export (app/tools/export_ralcwi_onnx.py) is missing")


def recorded_packets(count):
    recordings = sorted((ROOT / "data" / "raw").glob("2026-11-15/*_ralcwi.t98raw"), key=lambda p: -p.stat().st_size)
    if not recordings:
        pytest.skip("no RALCWI recording in data/raw")
    data = recordings[0].read_bytes()
    return [data[i:i + 36] for i in range(52, min(len(data), 52 + 36 * count), 36)]


def quality(**changes):
    value = dict(codec="ralcwi", crc_ok=True, parity_ok=True, mode=3, missed=0, sacch=dict(MsgType=1, CallStat=0, UserCode=0, MakerCode=None))
    sacch = changes.pop("sacch", None)
    value.update(changes)
    if sacch:
        value["sacch"] = {**value["sacch"], **sacch}
    return value


def step(now, payload, q=None, call_stat=0, channel=3):
    return dict(now=now, channel=channel, call_stat=call_stat, quality=q or quality(), payload_hex=payload.hex())


def run_both(tmp_path, steps, options):
    steps_file, reference = tmp_path / "steps.json", tmp_path / "reference.json"
    steps_file.write_text(json.dumps(dict(options=options, steps=steps)))
    done = subprocess.run([str(ROOT / "python" / "python.exe"), "-I", str(APP / "tools" / "ralcwi_live_reference.py"), str(steps_file), str(reference)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300, env=LIVE_ENV)
    assert done.returncode == 0, done.stderr
    done = subprocess.run([str(EXE), str(ROOT)], input=steps_file.read_text(), capture_output=True, text=True, encoding="utf-8", timeout=180, env=LIVE_ENV)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(reference.read_text())["out"], json.loads(done.stdout)["out"]


def assert_same(expected, actual, tolerance):
    assert len(expected) == len(actual)
    worst = 0
    for index, (want, got) in enumerate(zip(expected, actual)):
        if not want:
            continue
        assert got["reason"] == want["reason"], index
        assert got["actions"] == want["actions"], index
        assert len(got["pcm"]) == len(want["pcm"]), index
        if want["pcm"]:
            worst = max(worst, int(np.abs(np.array(got["pcm"], np.int32) - np.array(want["pcm"], np.int32)).max()))
    assert worst <= tolerance, worst


def scenario(packets):
    """One channel: a plain call, an identity gap, a secret call, a data burst, a call after silence, gaps and damage."""
    steps, now, i = [], 100.0, 0

    def take(count, q=None, call_stat=0, gap=0.08):
        nonlocal now, i
        for _ in range(count):
            steps.append(step(now, packets[i % len(packets)], q, call_stat))
            now += gap
            i += 1

    take(25)                                                        # a plain call
    take(3, quality(crc_ok=False))                                  # control frame not trusted: the call keeps its identity
    take(10, quality(missed=2))                                     # lost packets before the next one
    take(5, quality(mode=0))                                        # a data frame
    take(4, quality(mode=2))                                        # voice and data mixed
    take(6, quality(), call_stat=1)                                 # CallStat says secret: the call is replaced and muted
    take(6, quality(), call_stat=0)                                 # plain again: a new call
    steps.append(dict(idle=now + 0.5))
    now += 3.0                                                      # silence of 3 s: a new call
    take(2, quality(crc_ok=False))                                  # its first frames carry no trusted control: identity unknown, muted
    take(15)
    take(8, quality(station_hint=None, csm="A"))                    # station A
    take(8, quality(csm="B"))                                       # station B: another call
    take(6, quality(parity_ok=True, mode=3, sacch=dict(MsgType=10, CallStat=0, UserCode=0, MakerCode=101)))   # the secondary secret signature
    take(5)                                                         # stays muted inside that call
    now += 3.0
    take(6, quality(missed=1.5))                                    # an invalid gap value
    take(10)
    return steps


@pytest.mark.parametrize("name,options,tolerance", [
    ("no_agc", dict(speaker_agc=False), 1),
    ("agc", dict(speaker_agc=True), 6),
    ("agc_custom", dict(speaker_agc=True, agc_target_db=-10, agc_max_boost_db=12, agc_speed="fast", ralcwi_silence_gate=False), 6),
    ("no_fec_no_fill", dict(speaker_agc=False, ralcwi_fec=False, fill_lost_frames=False), 1),
])
def test_live_path(tmp_path, name, options, tolerance):
    steps = scenario(recorded_packets(200))
    expected, actual = run_both(tmp_path, steps, options)
    assert_same(expected, actual, tolerance)
    reasons = {step["reason"] for step in actual if step}
    assert {"Data", "RALCWI（秘話未対応）", "RALCWI（通話識別待ち）", "RALCWI（音声・データ混在は未対応）"} <= reasons
    assert any("ニューラルボコーダ" in reason for reason in reasons)


def test_disabled_decoder_is_muted(tmp_path):
    steps = [step(10.0 + i * 0.08, p) for i, p in enumerate(recorded_packets(6))]
    expected, actual = run_both(tmp_path, steps, dict(ralcwi_decode=False))
    assert_same(expected, actual, 0)
    assert all(not any(step["pcm"]) for step in actual)
