# -*- coding: utf-8 -*-
# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Qt-independent helpers for the GUI's config panel.

``preview_config`` resolves a backend TOML the same way the backend's
``--dry-run`` does, but in-process (backend_config imports no GNU Radio), so the
window can show what a config will actually do before starting anything.
``detect_sdrs`` lists the connected RTL-SDR and HackRF units so the window can tell
whether the config's driver is among them.
"""

from dataclasses import dataclass, field, replace
from pathlib import Path

from core.rf.backend_config import BackendConfig, apply_band, derive_rates, load_config_file, resolve_lo_offset


@dataclass
class ConfigPreview:
    ok: bool
    summary: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)


def preview_config(path, freq_err_offset_override=None, band=None) -> ConfigPreview:
    """Resolve a backend config path into a human-readable summary.

    An empty path means "no --config": the backend falls back to its built-in
    defaults (rtlsdr / 1.2 MHz). A missing or invalid file is reported as an
    error the window can show before the user hits Start.

    ``freq_err_offset_override`` (Hz), when given, is the per-unit calibration the
    GUI stores for this device and passes as ``--freq-err-offset``; the preview
    reflects it so the tuned frequency shown matches what will actually be used.
    ``band`` is the GUI's receive band (``--band``), applied after the override.
    """
    if band and (not path or not str(path).strip()):
        config = BackendConfig()
        if freq_err_offset_override is not None:
            config = replace(config, sdr=replace(config.sdr, freq_err_offset=freq_err_offset_override))
        return _summarize(apply_band(config, band), freq_err_offset_override is not None)
    if not path or not str(path).strip():
        summary = "No config file — built-in defaults (rtlsdr / 1.2 MHz)."
        if freq_err_offset_override is not None:
            summary += f"\nFreq err offset : {freq_err_offset_override:+g} Hz (saved calibration)"
        return ConfigPreview(ok=True, summary=summary)

    config_path = Path(str(path)).expanduser()
    if not config_path.exists():
        return ConfigPreview(ok=False, error=f"Config file not found: {config_path}")

    try:
        config = load_config_file(config_path)
    except Exception as exc:  # tomllib / coercion errors
        return ConfigPreview(ok=False, error=f"Could not read config: {exc}")

    if freq_err_offset_override is not None:
        config = replace(config, sdr=replace(config.sdr, freq_err_offset=freq_err_offset_override))
    if band:
        config = apply_band(config, band)
    return _summarize(config, freq_err_offset_override is not None)


def _summarize(config, saved_calibration) -> ConfigPreview:
    sdr = config.sdr
    try:
        rates = derive_rates(sdr, config.channelizer)
    except Exception as exc:
        return ConfigPreview(ok=False, error=f"Invalid channelizer / rate settings: {exc}")

    bandwidth = sdr.resolved_bandwidth()
    stream_args = sdr.resolved_stream_args()
    if sdr.driver == "hackrf":
        gains = sdr.resolved_hackrf_gains()
        gain_desc = ("Auto (start " if sdr.resolved_auto_gain() else "Manual (")
        gain_desc += f"LNA {gains.lna:g} dB, VGA {gains.vga:g} dB, AMP {'ON' if gains.amp else 'OFF'})"
    elif sdr.resolved_auto_gain():
        gain_desc = f"Auto (start {sdr.tuner_gain:g} dB)"
    elif sdr.agc:
        gain_desc = "AGC"
    else:
        element = sdr.gain_element or "overall"
        gain_desc = f"{sdr.tuner_gain:g} dB ({element})"

    err_note = " · saved calibration" if saved_calibration else ""
    lo = resolve_lo_offset(sdr, config.channelizer)
    lo_desc = (f"{lo:+,.0f} Hz (LO in the guard bins{', automatic' if sdr.lo_offset is None else ''})" if lo
               else "0 (LO at the band centre)")
    lines = [
        f"Device      : {sdr.device_string()}",
        f"Sample rate : {sdr.sample_rate:,.0f} Hz",
        f"Tuned freq  : {sdr.tuned_freq():,.0f} Hz  (err {sdr.resolved_freq_err_offset():+g} Hz{err_note})",
        f"LO offset   : {lo_desc}",
        f"Antenna     : {sdr.antenna or '(driver default)'}",
        f"Bias tee    : {'on' if sdr.bias_tee else 'off'}",
        f"Bandwidth   : {f'{bandwidth:,.0f} Hz' if bandwidth else '(device default)'}",
        f"Stream args : {stream_args or '(none)'}",
        f"Gain        : {gain_desc}",
        f"Squelch     : {config.demod.squelch_threshold:g} dB",
        f"Channels    : {config.channelizer.num_channels}"
        f"  (bin width err {rates.bin_width_error_hz:+.3f} Hz)",
    ]

    return ConfigPreview(ok=True, summary="\n".join(lines))


@dataclass
class DevicePreset:
    path: Path
    name: str
    description: str = ""


def _read_preset_header(path: Path):
    """(name, description) from a preset's leading comment lines.

    The first comment line is the display name; the rest form the description.
    Presets are plain backend TOML (the loader rejects a ``[meta]`` section), so
    this comment header is how a preset labels itself for the GUI.
    """
    comments = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    if comments:
                        break
                    continue
                if stripped.startswith("#"):
                    comments.append(stripped.lstrip("#").strip())
                    continue
                break  # first TOML content line ends the header
    except OSError:
        return path.stem, ""

    if not comments:
        return path.stem, ""
    return comments[0], " ".join(comments[1:])


def list_device_presets(devices_dir) -> list[DevicePreset]:
    """Device presets found in ``devices_dir``, sorted by filename."""
    directory = Path(devices_dir)
    if not directory.is_dir():
        return []
    presets = []
    for path in sorted(directory.glob("*.toml")):
        name, description = _read_preset_header(path)
        presets.append(DevicePreset(path=path, name=name, description=description))
    return presets


@dataclass
class SdrDevice:
    driver: str = ""
    label: str = ""
    serial: str = ""
    extra: dict = field(default_factory=dict)


def detect_sdrs(timeout=40):
    """Return (devices, error): the RTL-SDR and HackRF units that are connected and free.

    ``devices`` is None when the device layer (core/rf/sdrio) cannot be loaded. A unit another
    program has open is listed without a serial (labelled "(in use?)")."""
    try:
        from core.rf import sdr_device
        return [SdrDevice(driver=item["driver"], label=item["label"], serial=item["serial"],
                          extra={"index": str(item["index"])}) for item in sdr_device.list_devices()], ""
    except OSError as exc:
        return None, f"The SDR device layer cannot be loaded: {exc}"
