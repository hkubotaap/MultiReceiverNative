# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_preview.exe against app.config_preview.preview_config and core.rf.reception_plan.overview."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_preview.exe", NATIVE / "build" / "controller_preview.exe",
                        NATIVE / "build" / "Release" / "controller_preview.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_preview.exe is not built")
sys.path.insert(0, str(APP))


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(result.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply["result"]


def toml_text(rng):
    driver = rng.choice(["rtlsdr", "hackrf"])
    sdr = [f"driver = '{driver}'"]
    if rng.random() < .8:
        sdr.append(f"sample_rate = {rng.choice([1.2e6, 2.4e6, 1.024e6, 2.048e6, 3.2e6, 8e6, 10e6, 20e6, 1234567.0])}")
    if rng.random() < .7:
        sdr.append(f"center_freq = {rng.choice([351331250.0, 467e6, 154.4e6, 142.95e6, 148.5e6])}")
    if rng.random() < .6:
        sdr.append(f"tuner_gain = {rng.choice([0, 20, 30, 49.6, 55, 80, 113])}")
    for key, values in (("auto_gain", ["true", "false"]), ("agc", ["true", "false"]), ("bias_tee", ["true", "false"])):
        if rng.random() < .4:
            sdr.append(f"{key} = {rng.choice(values)}")
    if driver == "hackrf":
        for key, values in (("lna_gain", [0, 8, 16, 40]), ("vga_gain", [0, 10, 20, 62])):
            if rng.random() < .4:
                sdr.append(f"{key} = {rng.choice(values)}")
        if rng.random() < .4:
            sdr.append(f"amp = {rng.choice(['true', 'false'])}")
    if rng.random() < .3:
        sdr.append(f"antenna = '{rng.choice(['RX', 'TX/RX', ''])}'")
    if rng.random() < .3:
        sdr.append(f"bandwidth = {rng.choice([0, 1.5e6, 2.5e6])}")
    if rng.random() < .3:
        sdr.append(f"stream_args = '{rng.choice(['', 'bufflen=8192', 'x=1'])}'")
    if rng.random() < .3:
        sdr.append(f"lo_offset = {rng.choice([0, 100000, -200000.5])}")
    if rng.random() < .3:
        sdr.append(f"device_args = '{rng.choice(['serial=0042', 'serial=ABC,type=x'])}'")
    if rng.random() < .3:
        sdr.append(f"freq_offset = {rng.choice([0, 1000, -2500.5])}")
    if rng.random() < .3:
        sdr.append(f"freq_err_offset = {rng.choice([0, -340, 123.456, 77])}")
    if rng.random() < .3:
        sdr.append(f"gain_element = '{rng.choice(['TUNER', 'LNA', ''])}'")
    lines = ["[sdr]", *sdr]
    if rng.random() < .5:
        lines += ["[channelizer]", f"num_channels = {rng.choice([30, 97, 65, 126])}", f"pfb_num_channels = {rng.choice([48, 128, 256, 1024, 64])}"]
    if rng.random() < .5:
        lines += ["[demod]", f"squelch_threshold = {rng.choice([-25, -63.5, -100, -0.5])}"]
    if rng.random() < .6:
        lines += ["[reception]"] + rng.sample(["codec = 'ralcwi'", "modulation = 'pi4qpsk'", "dqpsk = true", "iq_trigger = false", "fsk = false"], rng.randrange(0, 3))
        for band in rng.sample(["351", "467", "taxi450", "t99", "154"], rng.randrange(0, 3)):
            lines += [f"[reception.{band}]"] + rng.sample(["codec = 'tokuder'", "modulation = '4fsk'", "iq_channel = false", "iq_manual = false"], rng.randrange(0, 3))
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("seed", range(120))
def test_the_native_preview_follows_the_python(tmp_path, monkeypatch, seed):
    from app.config_preview import preview_config
    from core.rf.reception_plan import load as load_plan, overview
    rng = random.Random(seed)
    monkeypatch.setenv("DCR_DEVICE_CALIBRATION", str(tmp_path / "none.json"))
    profile = ""
    if rng.random() < .9:
        profile = str(tmp_path / "p.toml")
        Path(profile).write_text(toml_text(rng), encoding="utf-8")
    band = rng.choice(["", "", "351", "467", "taxi450", "t99", "t99_142", "mlit_k", "154", "468"])
    override = rng.choice([None, None, 0.0, -123.5, 250.0])
    try:
        want = preview_config(profile, freq_err_offset_override=override, band=band or None)
        want = dict(ok=want.ok, summary=want.summary, error=want.error)
    except ValueError as exc:   # apply_band refuses (RTL-SDR on t99, ...)
        want = None
    reply = native(dict(profile=profile, band=band, freq_err=override, calibration=str(tmp_path / "none.json")))
    if want is None:
        assert not reply["preview"]["ok"]
        return
    if "Could not read config" in want["error"]:
        assert not reply["preview"]["ok"]
        return
    assert reply["preview"] == want
    try:
        plan_overview = overview(profile, band or None)
    except Exception:
        return
    got = reply["overview"]
    assert got["bands"] == plan_overview["bands"]
    assert {k: got[k] for k in ("editable", "error", "default", "codecs", "modulations")} == {k: plan_overview[k] for k in ("editable", "error", "default", "codecs", "modulations")}
