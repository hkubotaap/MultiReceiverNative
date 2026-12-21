# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ [reception] parser and resolver (controller_reception.exe) against core.rf.reception_plan."""
import json
import os
from pathlib import Path
import random
import subprocess

import pytest

from core.rf import channel_plan, reception_plan

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_reception.exe", NATIVE / "build" / "controller_reception.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_reception.exe is not built")
BAND_KEYS = [""] + [band.key for band in channel_plan.BUILTIN_BANDS]
FIELDS = ("codec", "modulation", "codec_source", "modulation_source", "fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger")


def native(path, band, frequencies):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(profile=str(path), band=band, frequencies=frequencies)).encode(), capture_output=True, timeout=30)
    reply = json.loads(result.stdout.decode("utf-8"))
    return reply["rows"] if reply["ok"] else None


def reference(path, band, frequencies):
    try:
        plan = reception_plan.load(path)
    except (OSError, ValueError, TypeError):
        return None
    chosen = channel_plan.BANDS_BY_KEY.get(band) if band else None
    rows = []
    for frequency in frequencies:
        resolved = reception_plan.resolve(plan, chosen, frequency)
        rows.append({name: getattr(resolved, name) for name in FIELDS})
    return rows


def frequencies_for(band):
    chosen = channel_plan.BANDS_BY_KEY.get(band)
    base = [None, 351200000, 142934375, 146934375 + 6250 * 8, 467112500.4]
    return base + ([c.frequency_hz for c in chosen.channels[:3]] if chosen else [])


def check(path):
    for band in BAND_KEYS:
        frequencies = frequencies_for(band)
        assert native(path, band, frequencies) == reference(path, band, frequencies), (path, band)


def test_no_profile_and_the_repository_profiles():
    check("")
    roots = (APP.parent, Path(os.environ.get("STD_T98_MAIN_ROOT", "D:/ai/DCR_Receiver")))
    for root in roots:
        for path in (root / "config" / "profiles").glob("*.toml"):
            check(path)


def test_generated_reception_tables(tmp_path):
    rng = random.Random(5)
    bands = [b.key for b in channel_plan.BUILTIN_BANDS]
    values = lambda: rng.choice(['"auto"', '"ambe2"', '"ralcwi"', '"tokuder"', '"4fsk"', '"pi4qpsk"', '"bogus"', "true", "1"])
    switches = lambda: rng.choice(["true", "false", "false", '"on"', "1"])
    for index in range(120):
        lines = ["[reception]"]
        for name in rng.sample(["codec", "modulation", "fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger"], rng.randrange(0, 4)):
            lines.append(f"{name} = {switches() if name not in ('codec', 'modulation') else values()}")
        if rng.random() < 0.1:
            lines.append("typo = true")
        for key in rng.sample(bands, rng.randrange(0, 4)):
            lines.append(f"[reception.{key}]" if key.isidentifier() or key.isdigit() else f'[reception."{key}"]')
            for name in rng.sample(["codec", "modulation", "fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger"], rng.randrange(0, 4)):
                lines.append(f"{name} = {switches() if name not in ('codec', 'modulation') else values()}")
        path = tmp_path / f"r{index}.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        check(path)
