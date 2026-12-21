# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ band table and backend configuration (controller_config.exe) against core.rf.channel_plan / backend_config and the
configuration part of Controller._configure. Also: the generated band_table.inc is current."""
import json
import math
import os
from pathlib import Path
import random
import subprocess

import pytest

from core.rf import channel_plan
from core.rf.backend_config import BackendConfig, apply_band, load_config_file

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_config.exe", NATIVE / "build" / "controller_config.exe") if p.is_file()), None)
needs_exe = pytest.mark.skipif(EXE is None, reason="controller_config.exe is not built")


def test_the_generated_band_table_is_current(monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("export_bands", APP / "tools" / "export_bands.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (NATIVE / "controller" / "band_table.inc").read_text(encoding="utf-8") == module.render(), "run app/tools/export_bands.py"


def native(profile="", band="", custom=""):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(profile=str(profile), band=band, custom_bands=str(custom))).encode("utf-8"),
                            capture_output=True, timeout=30)
    reply = json.loads(result.stdout.decode("utf-8"))
    return decode(reply) if reply["ok"] else None


def decode(value):
    if isinstance(value, dict):
        if list(value) == ["__float__"]:
            return float(value["__float__"])
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def reference(profile="", band=""):
    """Controller._configure, the part that depends on the profile and the band."""
    try:
        config = load_config_file(profile) if profile else BackendConfig()
        if band:
            if band not in channel_plan.BANDS_BY_KEY:
                band = ""
            else:
                config = apply_band(config, band)
        plan = channel_plan.BANDS_BY_KEY.get(band) or channel_plan.band_for_raster(
            config.sdr.center_freq, config.channelizer.channel_spacing, config.channelizer.num_channels)
        if plan:
            channels = [[c.slot_id, c.channel_number, c.group, c.frequency_hz] for c in plan.channels]
        else:
            count = config.channelizer.num_channels
            channels = [[i + 1, i + 1, "CH", config.sdr.center_freq + (i - count // 2) * config.channelizer.channel_spacing] for i in range(count)]
        gain = float(config.sdr.tuner_gain)
        hackrf = config.sdr.resolved_hackrf_gains() if config.sdr.driver == "hackrf" else None
        if hackrf:
            gain = hackrf.total_db
        return dict(band=band, channels=channels, gain=gain, auto_gain=bool(config.sdr.auto_gain if config.sdr.auto_gain is not None else config.sdr.agc),
                    hardware_agc=bool(config.sdr.agc), squelch=float(config.demod.squelch_threshold),
                    hackrf=None if not hackrf else [hackrf.lna, hackrf.vga, hackrf.amp, hackrf.total_db], plan=plan.key if plan else None,
                    sdr={k: getattr(config.sdr, k) for k in config.sdr.__dataclass_fields__}, channelizer={k: getattr(config.channelizer, k) for k in config.channelizer.__dataclass_fields__},
                    demod={k: getattr(config.demod, k) for k in config.demod.__dataclass_fields__})
    except Exception:
        return None


def same(a, b):
    if isinstance(a, (list, tuple)):
        return isinstance(b, (list, tuple)) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool) and (a == b or (math.isnan(a) and math.isnan(b)))
    return type(a) is type(b) and a == b


def compare(profile="", band=""):
    want, got = reference(profile, band), native(profile, band)
    assert (want is None) == (got is None), (profile, band, want, got)
    if want is None:
        return
    assert got["band"] == want["band"] and got["plan"] == want["plan"]
    assert same(got["channels"], want["channels"]), (profile, band)
    for key in ("gain", "auto_gain", "hardware_agc", "squelch"):
        assert same(got[key], want[key]), (key, got[key], want[key])
    assert same(got["hackrf_gains"] and [got["hackrf_gains"][k] for k in ("lna", "vga", "amp", "total")], want["hackrf"])
    for section in ("sdr", "channelizer", "demod"):
        got_section = got["config"][section]
        for key, value in want[section].items():
            if key == "auto_gain_call_freqs":
                value = list(value)
            assert same(got_section[key], value), (profile, band, section, key, got_section[key], value)


def band_keys():
    return [""] + [band.key for band in channel_plan.BANDS] + ["nonexistent"]


@needs_exe
def test_every_band_with_no_profile():
    for band in band_keys():
        compare("", band)


@needs_exe
@pytest.mark.parametrize("path", sorted(p for root in (APP.parent, Path(os.environ.get("STD_T98_MAIN_ROOT", r"D:/ai/DCR_Receiver"))) for p in (root / "config" / "profiles").glob("*.toml")), ids=lambda p: p.name)
def test_repository_profiles_on_every_band(path):
    for band in band_keys():
        compare(path, band)


@needs_exe
def test_generated_profiles(tmp_path):
    rng = random.Random(11)
    for index in range(150):
        lines = []
        sdr = []
        driver = rng.choice(["rtlsdr", "hackrf", "rtlsdr"])
        sdr.append(f'driver = "{driver}"')
        for key, choices in (("sample_rate", [1200000, 2000000, 2e6, 2400000.5]), ("center_freq", [351331250, 467200000, 154500000.0, 0]),
                             ("freq_offset", [0, 1000, -2500.5]), ("freq_err_offset", [1536, -340, 0.5, 12]), ("tuner_gain", [30, 55, 49.6, 80, 0]),
                             ("agc", [True, False]), ("auto_gain", [True, False]), ("freq_auto", [True, False]), ("bias_tee", [True, False]),
                             ("lna_gain", [0, 16, 40, 7]), ("vga_gain", [0, 20, 62, 3]), ("amp", [True, False]),
                             ("auto_gain_call_freqs", [[351200000, 351206250], "351200000,351206250", [], [-1]]), ("antenna", ["RX"])):
            if rng.random() < 0.35:
                value = rng.choice(choices)
                sdr.append(f"{key} = {json.dumps(value)}" if not isinstance(value, bool) else f"{key} = {str(value).lower()}")
        lines.append("[sdr]")
        lines += sdr
        if rng.random() < 0.8:
            lines += ["[channelizer]", f"num_channels = {rng.choice([30, 65, 97, 126])}", f"pfb_num_channels = {rng.choice([48, 64, 128, 128.0])}"]
        if rng.random() < 0.5:
            lines += ["[demod]", f"squelch_threshold = {rng.choice([-100, -25, -60.5])}"]
        if rng.random() < 0.15:
            lines += ["[sdr.extra]", "x = 1"]
        path = tmp_path / f"p{index}.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for band in rng.sample(band_keys(), 4):
            compare(path, band)


@needs_exe
def test_unknown_keys_and_sections_are_rejected(tmp_path):
    for text in ("[sdr]\ntypo = 1\n", "[nothing]\nx = 1\n", "[channelizer]\nbad = 2\n", "[demod]\nbad = 2\n"):
        path = tmp_path / "p.toml"
        path.write_text(text, encoding="utf-8")
        assert reference(path) is None and native(path) is None


@needs_exe
def test_user_bands(tmp_path, monkeypatch):
    items = [dict(key="u1", name="mine", first_hz=467000000, count=20, group="X", first_number=3),
             dict(key="u2", name="  ", first_hz=467000000, count=20), dict(key="v3", name="bad prefix", first_hz=467000000, count=2),
             dict(key="u4", name="too many", first_hz=467000000, count=98), dict(key="u5", name="low", first_hz=1000, count=2),
             dict(key="351", name="clash", first_hz=467000000, count=2), dict(key="u6", name="long group", first_hz=467000000, count=2, group="x" * 13),
             dict(key="u7", name="ok", first_hz=154500000, count=97), dict(key="u1", name="dup", first_hz=467000000, count=2), dict(name="no key"),
             dict(key="u8", name="string numbers", first_hz="467000000", count="5")]
    path = tmp_path / "custom_bands.json"
    path.write_text(json.dumps(dict(bands=items), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("STD_T98_CUSTOM_BANDS", str(path))
    channel_plan.reload_bands(path)
    try:
        keys = [b.key for b in channel_plan.BANDS if b.key.startswith("u")]
        assert keys == ["u1", "u7", "u8"]
        for key in keys:
            want, got = reference("", key), native("", key, path)
            assert got is not None and same(got["channels"], want["channels"]) and got["plan"] == want["plan"]
            assert same(got["config"]["sdr"]["center_freq"], want["sdr"]["center_freq"]) and same(got["config"]["sdr"]["freq_err_offset"], want["sdr"]["freq_err_offset"])
        assert native("", "u2", path)["band"] == ""      # a rejected user band is no band
    finally:
        monkeypatch.undo()
        channel_plan.reload_bands()
