# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Frequency calibration remembered per SDR unit (driver + serial).

Every RTL-SDR / HackRF has its own crystal error, so a measured correction belongs
to the unit, not to a profile. It is kept in ``config/device_calibration.json`` as
ppm (the crystal's error does not depend on the band) and turned back into Hz at
the profile's own frequency, the unit ``[sdr].freq_err_offset`` is written in.

A unit is known by the ``serial=`` in the profile's ``device_args``. A profile that
does not name a unit keeps its own ``freq_err_offset`` as before.
"""
import json
import os
from dataclasses import replace
from pathlib import Path

STORE_ENV = "DCR_DEVICE_CALIBRATION"
KEY = "freq_err_ppm"


def store_path() -> Path:
    override = os.environ.get(STORE_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "config" / "device_calibration.json"


def device_serial(device_args):
    """The ``serial=`` value in ``device_args`` ("serial=0001,index=1"), or ""."""
    for part in str(device_args or "").split(","):
        key, _, value = part.strip().partition("=")
        if key.strip().lower() == "serial" and value.strip():
            return value.strip()
    return ""


def unit_key(driver, serial):
    """The store key of one unit, or None when its serial is unknown."""
    driver, serial = str(driver or "").strip().lower(), str(serial or "").strip()
    return f"{driver}:{serial}" if driver and serial else None


def reference_hz(sdr_cfg):
    """The frequency a profile's freq_err_offset was measured at."""
    return float(sdr_cfg.center_freq) + float(sdr_cfg.freq_offset)


def hz_to_ppm(hz, reference):
    return float(hz) / float(reference) * 1e6


def ppm_to_hz(ppm, reference):
    return float(ppm) * float(reference) / 1e6


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def lookup_ppm(driver, serial, path=None):
    """The saved correction (ppm) of this unit, or None."""
    key = unit_key(driver, serial)
    if key is None:
        return None
    entry = _read(path or store_path()).get(key)
    value = entry.get(KEY) if isinstance(entry, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def save_ppm(driver, serial, ppm, path=None):
    """Remember ``ppm`` for this unit (None forgets it). False when the unit has no serial."""
    key = unit_key(driver, serial)
    if key is None:
        return False
    path = Path(path or store_path())
    data = _read(path)
    if ppm is None:
        data.pop(key, None)
    else:
        data[key] = {KEY: round(float(ppm), 6)}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return True


def saved_offset_hz(sdr_cfg, path=None):
    """The unit's saved correction in Hz at the profile's frequency, or None."""
    reference = reference_hz(sdr_cfg)
    if reference <= 0:
        return None
    ppm = lookup_ppm(sdr_cfg.driver, device_serial(sdr_cfg.device_args), path)
    return None if ppm is None else ppm_to_hz(ppm, reference)


def save_offset_hz(sdr_cfg, hz, path=None):
    """Remember ``hz`` (at the profile's frequency) for the unit the profile names."""
    reference = reference_hz(sdr_cfg)
    if reference <= 0:
        return False
    return save_ppm(sdr_cfg.driver, device_serial(sdr_cfg.device_args),
                    None if hz is None else hz_to_ppm(hz, reference), path)


def with_saved_offset(sdr_cfg, path=None):
    """``sdr_cfg`` with the unit's saved correction, when it has one."""
    hz = saved_offset_hz(sdr_cfg, path)
    return sdr_cfg if hz is None else replace(sdr_cfg, freq_err_offset=hz)
