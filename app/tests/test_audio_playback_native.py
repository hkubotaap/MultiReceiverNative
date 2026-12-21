# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's audio_ambe.exe (audio/ambe_call.cpp over the C playback core) against core.audio.native_playback.NativePlayback: the PCM, payloads, reasons and AGC of AMBE+2 calls."""
import json
from pathlib import Path
import random
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_ambe.exe", NATIVE / "build" / "audio_ambe.exe", NATIVE / "build" / "Release" / "audio_ambe.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_ambe.exe is not built")
sys.path.insert(0, str(APP))

from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket


def native(calls):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(calls=calls)).encode("utf-8"), capture_output=True, timeout=120)
    return json.loads(result.stdout.decode("utf-8"))["calls"]


def random_quality(rng):
    quality = {}
    if rng.random() < .8:
        quality["mode"] = rng.choice([3, 3, 3, 2, 1, 0, -1])
    if rng.random() < .8:
        quality["crc_ok"] = rng.random() < .8
    if rng.random() < .8:
        quality["parity_ok"] = rng.random() < .85
    if rng.random() < .6:
        quality["missed"] = rng.choice([0, 0, 1, 2, 5])
    if rng.random() < .6:
        quality["sacch"] = {"MsgType": rng.choice([0, 1, 2, 5])}
    if rng.random() < .25:
        quality["soft_fec"] = {"blocks": bytes(rng.randrange(256) for _ in range(36)).hex(), "errors": [[rng.randrange(5), rng.randrange(20)] for _ in range(4)]}
    if rng.random() < .05:
        quality["codec"] = rng.choice(["ralcwi", "ambe2"])
    return quality


def random_options(rng):
    options = {}
    for name in ("noise_suppression", "crc_concealment", "pitch_plc", "speaker_agc", "ambe_high_band_shelf", "soft_voice_fec", "rich_undefined_as_voice"):
        if rng.random() < .25:
            options[name] = rng.random() < .5
    if rng.random() < .3:
        options["playback_quality_min_percent"] = rng.choice([0, 50, 85, 99.5])
    if rng.random() < .3:
        options.update(rng.choice([dict(agc_target_db=-12), dict(agc_max_boost_db=10, agc_speed="slow"), dict(agc_floor_db=-50, agc_speed="fast"), dict(agc_speed="normal")]))
    return options


def packet(rng, index, burst):
    return VoiceBurstPacket(index, 3, rng.choice([0, 0, 0, 1]), 0, index, VOICE_FORMAT_RAW_3600, burst, random_quality(rng))


@pytest.mark.parametrize("seed", range(25))
def test_ambe_calls_follow_the_python(seed):
    from core.audio.native_playback import NativePlayback, available, option_values, packet_values
    if not available():
        pytest.skip("the Python native playback is not available")
    rng = random.Random(seed)
    agc_gain = rng.choice([1.0, 0.5, 2.0])
    # a call: the same stream of bursts with a few repeated, damaged and lost ones
    bursts, steps, packets = [], [], []
    for i in range(rng.randrange(8, 40)):
        burst = bytes(rng.randrange(256) for _ in range(36)) if rng.random() < .7 or not bursts else bursts[-1]
        bursts.append(burst)
        p = packet(rng, i, burst)
        packets.append(p)
        steps.append(dict(op="decode", packet=p.encode().hex(), key=rng.choice([0, 0, 0, 12345]), options=random_options(rng)))
        if rng.random() < .15:
            steps.append(dict(op="conceal", frames=rng.randrange(1, 4), options=random_options(rng)))
        if rng.random() < .1:
            steps.append(dict(op="new_segment"))
        if rng.random() < .08:
            steps.append(dict(op="secret", value=rng.choice([None, True, False])))
    got = native([dict(agc_gain=agc_gain, steps=steps)])[0]
    decoder = NativePlayback(agc_gain)
    pending = iter(packets)
    for step, reply in zip(steps, got):
        if step["op"] == "decode":
            p = next(pending)
            wanted_options = step["options"]
            if packet_values(p) is None or option_values(wanted_options) is None:
                assert reply["taken"] is False
                continue
            pcm, payloads = decoder.decode(p, step["key"], wanted_options, None)
            assert reply["taken"] is True
            assert reply["pcm"] == np.asarray(pcm, np.int16).tobytes().hex(), (seed, step)
            assert reply["payloads"] == ([x.hex() for x in payloads] if payloads else None) or (not payloads and reply["payloads"] is None), (seed, step)
        elif step["op"] == "conceal":
            assert reply["pcm"] == decoder.conceal_missing(step["frames"], step["options"]).tobytes().hex()
        elif step["op"] == "new_segment":
            decoder.agc.new_segment()
        elif step["op"] == "secret":
            decoder.secret = step["value"]
        assert reply["reason"] == decoder.last_reason, (seed, step)
        assert reply["actions"] == list(decoder.recording_actions)
        assert reply["secret"] == decoder.secret
        assert reply["agc"] == pytest.approx([decoder.agc.gain, decoder.agc.env, decoder.agc.fast_left], rel=1e-12, abs=1e-12)


def test_the_playback_tables_are_current():
    """audio/playback_tables.inc is generated by tools/export_playback_tables.py."""
    from tools import export_playback_tables
    assert export_playback_tables.OUTPUT.read_text(encoding="utf-8") == export_playback_tables.render(), "run app/tools/export_playback_tables.py"


@pytest.mark.parametrize("seed", range(20))
def test_upsampling_and_the_lost_frame_fill_follow_the_python(seed):
    from core.audio.native_playback import NativePlayback, available
    if not available():
        pytest.skip("the Python native playback is not available")
    import std_t98_multi_audio_service as service
    rng = random.Random(seed)
    steps = []
    for i in range(rng.randrange(10, 30)):
        kind = rng.choice(["upsample", "upsample", "fill", "decode"])
        if kind == "upsample":
            count = rng.choice([0, 1, 7, 160, 640])
            samples = [rng.choice([rng.randrange(-32768, 32768), 32767, -32768, 0]) for _ in range(count)]
            steps.append(dict(op="upsample", pcm=np.array(samples, np.int16).tobytes().hex(), hq=rng.random() < .6))
        elif kind == "fill":
            quality = rng.choice([{}, {"missed": 0}, {"missed": rng.randrange(0, 20)}, {"missed": "3"}, {"missed": -2}, {"missed": 2.7}, {"missed": True}])
            options = rng.choice([{}, {"fill_lost_frames": False}, {"hq_resampler": False}, {"hq_resampler": True, "pitch_plc": False}])
            steps.append(dict(op="fill", quality=quality, options=options, room=rng.choice([0, 1, 5, 12, 40])))
        else:
            steps.append(dict(op="decode", packet=packet(rng, i, bytes(rng.randrange(256) for _ in range(36))).encode().hex(), key=0, options={}))
    got = native([dict(agc_gain=1.0, steps=steps)])[0]
    decoder = NativePlayback(1.0)
    for step, reply in zip(steps, got):
        if step["op"] == "upsample":
            pcm = np.frombuffer(bytes.fromhex(step["pcm"]), np.int16)
            assert reply["pcm"] == decoder.upsample(pcm, 6, step["hq"]).hex(), (seed, step)
        elif step["op"] == "fill":
            try:
                chunks = service._lost_frame_fill(decoder, step["quality"], step["options"], step["room"])
            except (TypeError, ValueError):
                chunks = []
            assert reply["chunks"] == [c.hex() for c in chunks], (seed, step)
        else:
            from ipc.message_schema import VoiceBurstPacket
            received = VoiceBurstPacket.decode(bytes.fromhex(step["packet"]))
            if decoder.takes(received, 0, {}):
                decoder.decode(received, 0, {}, None)
