# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ profile editing (controller_profile_edit.exe) against app.profile_store: the profile file's bytes after the controller's writes."""
import json
from pathlib import Path
import random
import subprocess

import pytest

from app import profile_store
from core.rf.hackrf_gain import HackRFGains

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_profile_edit.exe", NATIVE / "build" / "controller_profile_edit.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_profile_edit.exe is not built")

TEMPLATES = [
    "# RTL-SDR\n[sdr]\nfreq_auto = true\ndevice_args = 'serial=00000001'\nagc = false\ntuner_gain = 55\nauto_gain = true\ndriver = \"rtlsdr\"\n\n[demod]\nsquelch_threshold = -100\n\n[channelizer]\nnum_channels = 97\n",
    "[sdr]\ndriver = 'hackrf'\n# note\nlna_gain = 16\n",
    "# only a comment\n",
    "[demod]\nsquelch_threshold = -25.0 # trailing\n[sdr]\nagc = true\n",
    "",
    "[reception.351]\ndqpsk = true\n",
]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def test_the_controller_writes_leave_the_same_bytes(tmp_path):
    rng = random.Random(61)
    for index in range(150):
        template = rng.choice(TEMPLATES)
        want, got = tmp_path / f"want{index}.toml", tmp_path / f"got{index}.toml"
        for path in (want, got):
            path.write_bytes(template.replace("\n", "\r\n").encode("utf-8") if rng.random() < 0 else template.encode("utf-8"))
        ops = []
        for _ in range(rng.randrange(1, 6)):
            kind = rng.choice(["squelch", "gain", "scalar"])
            if kind == "squelch":
                value = rng.choice([-100, -63.5, -25.0, 0, -0.5, -100.0, 12])
                profile_store.write_squelch_threshold(want, value)
                ops.append(dict(op="squelch", value=value))
            elif kind == "gain":
                auto, gain, hardware = rng.choice([True, False]), rng.choice([0, 30.0, 49.5, 55, 113.0, 80.0]), rng.choice([None, True, False])
                if rng.random() < 0.4:
                    gains = HackRFGains.from_total(gain, rng.choice([True, False]))
                    profile_store.write_gain_settings(want, auto, gains.total_db, gains, hardware_agc=hardware)
                    ops.append(dict(op="gain", **{"auto": auto, "gain": gains.total_db, "hackrf": dict(lna=gains.lna, vga=gains.vga, amp=gains.amp), "hardware_agc": hardware}))
                else:
                    profile_store.write_gain_settings(want, auto, gain, None, hardware_agc=hardware)
                    ops.append(dict(op="gain", **{"auto": auto, "gain": gain, "hackrf": None, "hardware_agc": hardware}))
            else:
                section, key = rng.choice([("sdr", "antenna"), ("sdr", "bias_tee"), ("sdr", "freq_err_offset"), ("demod", "squelch_threshold"), ("newsec", "x")])
                value = rng.choice([None, True, 12, 1536.0, -3.5, "RX", "it's", 'say "hi"', "日本語"])
                profile_store._edit_profile(want, [(section, key, value)])
                ops.append(dict(op="scalar", section=section, key=key, value=value))
        reply = native(dict(path=str(got), ops=ops))
        assert reply["ok"], reply
        assert got.read_bytes() == want.read_bytes(), (template, ops)
