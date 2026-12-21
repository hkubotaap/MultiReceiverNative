# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ control packet encoders (controller_control.exe) against ipc.message_schema.Control*Packet."""
import json
from pathlib import Path
import random
import struct
import subprocess

import pytest

from ipc import message_schema as m

NATIVE = Path(__file__).resolve().parents[2] / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_control.exe", NATIVE / "build" / "controller_control.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_control.exe is not built")


def python_packet(control):
    """The Python encoding of a control dict, or None where the Python raises."""
    kind = control.get("type")
    try:
        if kind == "squelch":
            return m.ControlSquelchPacket(threshold_db=control["threshold_db"]).encode()
        if kind == "gain":
            return m.ControlGainPacket(control["auto"], control["gain_db"], control["hardware_agc"]).encode()
        if kind == "hackrf_gain":
            return m.ControlHackRFGainPacket(control["auto"], control["lna"], control["vga"], control["amp"]).encode()
        if kind == "correct_iq":
            return m.ControlCorrectIQPacket(control["enabled"]).encode()
        if kind == "freq_auto":
            return m.ControlFreqAutoPacket(control["enabled"]).encode()
        if kind == "auto_gain":
            return m.ControlAutoGainPacket(control["call_hold"], control["max_gain_db"]).encode()
        if kind == "call_channels":
            return m.ControlCallChannelsPacket(tuple(control["frequencies"]), control["only"]).encode()
        if kind == "eye_channels":
            return m.ControlEyeChannelsPacket(tuple(control["channels"]), control["include_idle"]).encode()
        if kind == "band":
            return m.ControlBandPacket(control["center_hz"], control["num_channels"]).encode()
        if kind == "iq_capture":
            return m.ControlIqCapturePacket(control["seconds"], control["path"]).encode()
    except (ValueError, OverflowError, struct.error, TypeError, KeyError):
        return None
    return None


def native_packets(controls):
    result = subprocess.run([str(EXE)], input=json.dumps(controls, ensure_ascii=False).encode("utf-8"), capture_output=True, check=True)
    return [None if item is None else bytes.fromhex(item) for item in json.loads(result.stdout.decode("utf-8"))]


def check(controls):
    got, want = native_packets(controls), [python_packet(control) for control in controls]
    for control, mine, theirs in zip(controls, got, want):
        assert mine == theirs, control


def test_each_control_matches_the_python_encoding():
    check([
        dict(type="squelch", threshold_db=-50), dict(type="squelch", threshold_db=-87.25), dict(type="squelch", threshold_db=0),
        dict(type="squelch", threshold_db=1e40), dict(type="squelch", threshold_db=-1e39), dict(type="squelch"),
        dict(type="gain", auto=False, gain_db=30, hardware_agc=True), dict(type="gain", auto=True, gain_db=0.0, hardware_agc=True),
        dict(type="gain", auto=True, gain_db=42.5, hardware_agc=False), dict(type="gain", auto=False, gain_db=-1, hardware_agc=False),
        dict(type="hackrf_gain", auto=False, lna=16, vga=20, amp=True), dict(type="hackrf_gain", auto=True, lna=40.0, vga=62, amp=False),
        dict(type="hackrf_gain", auto=False, lna=17, vga=20, amp=True), dict(type="hackrf_gain", auto=False, lna=16, vga=21, amp=True),
        dict(type="hackrf_gain", auto=False, lna=48, vga=20, amp=True), dict(type="hackrf_gain", auto=False, lna=-8, vga=20, amp=True),
        dict(type="hackrf_gain", auto=False, lna=16, vga=20, amp=1), dict(type="hackrf_gain", auto=1, lna=16, vga=20, amp=True),
        dict(type="hackrf_gain", auto=False, lna=True, vga=20, amp=True), dict(type="hackrf_gain", auto=False, lna=0, vga=0, amp=False),
        dict(type="correct_iq", enabled=True), dict(type="correct_iq", enabled=False), dict(type="correct_iq", enabled=1),
        dict(type="freq_auto", enabled=True), dict(type="freq_auto", enabled="yes"),
        dict(type="auto_gain", call_hold=True, max_gain_db=40), dict(type="auto_gain", call_hold=False, max_gain_db=0),
        dict(type="auto_gain", call_hold=True, max_gain_db=-1), dict(type="auto_gain", call_hold=1, max_gain_db=3),
        dict(type="call_channels", frequencies=[], only=False), dict(type="call_channels", frequencies=[351212500, 351262500.4], only=True),
        dict(type="call_channels", frequencies=[0.5, 1.5, 2.5], only=False), dict(type="call_channels", frequencies=[0.4], only=False),
        dict(type="call_channels", frequencies=[4294967295, 4294967296], only=False), dict(type="call_channels", frequencies=[-5], only=False),
        dict(type="call_channels", frequencies=[100], only=1), dict(type="call_channels", frequencies=[2.5e9], only=False),
        dict(type="eye_channels", channels=[], include_idle=False), dict(type="eye_channels", channels=[0, 3, 65535], include_idle=True),
        dict(type="eye_channels", channels=[65536], include_idle=False), dict(type="eye_channels", channels=[-1], include_idle=False),
        dict(type="eye_channels", channels=[3.9, -0.5], include_idle=False), dict(type="eye_channels", channels=[1], include_idle="x"),
        dict(type="band", center_hz=351293750, num_channels=97), dict(type="band", center_hz=351293750.5, num_channels=65535),
        dict(type="band", center_hz=0, num_channels=97), dict(type="band", center_hz=-1, num_channels=97),
        dict(type="band", center_hz=351e6, num_channels=0), dict(type="band", center_hz=351e6, num_channels=65536),
        dict(type="band", center_hz=351e6, num_channels=5.5), dict(type="band", center_hz=351e6, num_channels=5.0),
        dict(type="iq_capture", seconds=60, path="D:\\data\\iq_capture\\a.cf32"), dict(type="iq_capture", seconds=0.5, path="日本語/パス.cf32"),
        dict(type="iq_capture", seconds=0, path="x"), dict(type="iq_capture", seconds=3600, path="x"), dict(type="iq_capture", seconds=3601, path="x"),
        dict(type="iq_capture", seconds=10, path=""), dict(type="iq_capture", seconds=10, path="p" * 65535), dict(type="iq_capture", seconds=10, path="p" * 65536),
        dict(type="nonsense"), dict(),
    ])


def test_random_controls_match():
    rng = random.Random(91)
    controls = []
    numbers = [0, 1, -1, 8, 16, 40, 62, 63, 2.5, 100, -50.5, 1e10, 1e300, 351293750, 65535, 65536]
    for _ in range(3000):
        kind = rng.choice(["squelch", "gain", "hackrf_gain", "correct_iq", "freq_auto", "auto_gain", "call_channels", "eye_channels", "band", "iq_capture"])
        flag = lambda: rng.choice([True, False, True, False, 0, 1])
        number = lambda: rng.choice(numbers)
        control = dict(type=kind)
        if kind == "squelch": control.update(threshold_db=number())
        elif kind == "gain":   # the Python takes any truthy value; the controller passes real booleans, as here
            control.update(auto=rng.choice([True, False]), gain_db=number(), hardware_agc=rng.choice([True, False]))
        elif kind == "hackrf_gain": control.update(auto=flag(), lna=number(), vga=number(), amp=flag())
        elif kind in ("correct_iq", "freq_auto"): control.update(enabled=flag())
        elif kind == "auto_gain": control.update(call_hold=flag(), max_gain_db=number())
        elif kind == "call_channels": control.update(frequencies=[number() for _ in range(rng.randrange(0, 4))], only=flag())
        elif kind == "eye_channels": control.update(channels=[number() for _ in range(rng.randrange(0, 4))], include_idle=flag())
        elif kind == "band": control.update(center_hz=number(), num_channels=number())
        else: control.update(seconds=number(), path=rng.choice(["", "a", "dir\\file.cf32"]))
        controls.append(control)
    check(controls)
