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
"""Per-unit device profiles: the layer-B text configs.

Presets in devices/ are model definitions (layer A, shared, unchanging). A
*profile* is a copy of one that a user keeps per radio, carrying the per-unit
values -- above all the frequency calibration -- as plain TOML. The backend
takes a single --config file, so a profile is a complete config, not an overlay.

tomllib is read-only, so writing a calibration back edits just the one
``[sdr].freq_err_offset`` line, preserving the template's comments. That is all
the GUI needs to write; nothing here rewrites a whole TOML document. The line
editing and the file read/write run in C (native_ui/src/settings_toml.c via
core.native_settings); the Python below is the reference it matches. Reading
values stays with tomllib, the parser the receiver itself reads profiles with.
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from core import native_settings, settings_files

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None


@dataclass
class Profile:
    path: Path
    name: str


def profiles_dir() -> Path:
    """Default profile directory: config/profiles in the distribution folder."""
    return Path(__file__).resolve().parents[2] / "config" / "profiles"


def list_profiles(directory=None) -> list[Profile]:
    """Profiles in ``directory`` (default: profiles_dir()), named by filename."""
    directory = Path(directory) if directory is not None else profiles_dir()
    if not directory.is_dir():
        return []
    return [Profile(path=path, name=path.stem) for path in sorted(directory.glob("*.toml"))]


def create_profile(template_path, name, directory=None) -> Path:
    """Copy a device template into a new profile ``<directory>/<name>.toml``.

    The copy keeps the template's comments. Raises FileExistsError if a profile
    of that name already exists, so the caller can confirm an overwrite.
    """
    directory = Path(directory) if directory is not None else profiles_dir()
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{name}.toml"
    if dest.exists():
        raise FileExistsError(str(dest))
    shutil.copy2(template_path, dest)
    return dest


def read_freq_err_offset(profile_path):
    """The profile's [sdr].freq_err_offset, or None if unset/unreadable."""
    if tomllib is None:  # pragma: no cover
        return None
    try:
        with open(profile_path, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError):
        return None
    value = data.get("sdr", {}).get("freq_err_offset")
    return value if isinstance(value, (int, float)) else None


def read_squelch_threshold(profile_path):
    """The profile's [demod].squelch_threshold, or None if unset/unreadable."""
    if tomllib is None:  # pragma: no cover
        return None
    try:
        with open(profile_path, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError):
        return None
    value = data.get("demod", {}).get("squelch_threshold")
    return value if isinstance(value, (int, float)) else None


def _format_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value) if isinstance(value, str) else str(value)


def _reference_set_toml_scalar(text: str, section: str, key: str, value) -> str:
    """Set ``[section] key = value`` in a TOML string, preserving comments.

    Replaces the key in place if present, inserts it under an existing section
    header otherwise, and appends the section if it is missing. ``value=None``
    removes the key. Only handles top-level sections and simple scalars, which
    is all a device profile needs.
    """
    lines = text.splitlines()
    header = f"[{section}]"
    section_start = None
    section_end = len(lines)

    for index, line in enumerate(lines):
        if line.strip() == header:
            section_start = index
            for later in range(index + 1, len(lines)):
                if lines[later].strip().startswith("["):
                    section_end = later
                    break
            break

    def is_key_line(line):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            return False
        name = stripped.split("=", 1)[0].strip() if "=" in stripped else ""
        return name == key

    if section_start is not None:
        key_index = next(
            (i for i in range(section_start + 1, section_end) if is_key_line(lines[i])),
            None,
        )
        if value is None:
            if key_index is not None:
                del lines[key_index]
        elif key_index is not None:
            lines[key_index] = f"{key} = {_format_scalar(value)}"
        else:
            lines.insert(section_start + 1, f"{key} = {_format_scalar(value)}")
    elif value is not None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(header)
        lines.append(f"{key} = {_format_scalar(value)}")

    return "\n".join(lines) + "\n"


def set_toml_scalar(text: str, section: str, key: str, value) -> str:
    """Set ``[section] key = value`` in a TOML string, preserving comments (see the reference above)."""
    library = native_settings.library()
    if library is not None:
        edited = library.set_toml_text(text, [(section, key, None if value is None else _format_scalar(value))])
        if edited is not NotImplemented:
            return edited
    return _reference_set_toml_scalar(text, section, key, value)


def _edit_profile(profile_path, edits):
    """Apply [(section, key, value)] to the profile file as read_text + set_toml_scalar... + write_text."""
    path = Path(profile_path)
    library = native_settings.library()
    if library is not None:
        formatted = [(section, key, None if value is None else _format_scalar(value)) for section, key, value in edits]
        if library.edit_toml_file(os.fspath(path), formatted, settings_files.CRLF) is not NotImplemented:
            return
    text = path.read_text(encoding="utf-8")
    for section, key, value in edits:
        text = _reference_set_toml_scalar(text, section, key, value)
    path.write_text(text, encoding="utf-8")


def write_freq_err_offset(profile_path, value) -> None:
    """Write (or clear, if value is None) [sdr].freq_err_offset in the profile."""
    _edit_profile(profile_path, [("sdr", "freq_err_offset", value)])


def write_squelch_threshold(profile_path, value) -> None:
    """Write (or clear, if value is None) [demod].squelch_threshold in the profile."""
    _edit_profile(profile_path, [("demod", "squelch_threshold", value)])


def read_gain_settings(profile_path):
    """Return (auto_gain, tuner_gain, driver, hardware_agc)."""
    try:
        with open(profile_path, "rb") as handle:
            sdr = tomllib.load(handle).get("sdr", {})
    except (OSError, ValueError, AttributeError):
        return None, None, None, None
    return sdr.get("auto_gain"), sdr.get("tuner_gain"), sdr.get("driver"), sdr.get("agc")


def read_hackrf_gain_settings(profile_path):
    from core.rf.backend_config import load_config_file
    return load_config_file(profile_path).sdr.resolved_hackrf_gains()


def write_gain_settings(profile_path, auto_gain, tuner_gain, hackrf_gains=None, hardware_agc=None):
    """Store the gain setting. ``hardware_agc`` picks what "auto" means:
    the device's own AGC ([sdr] agc = true) or our level controller."""
    edits = [("sdr", "auto_gain", bool(auto_gain)), ("sdr", "tuner_gain", float(tuner_gain))]
    if hackrf_gains is not None:
        edits += [("sdr", key, value) for key, value in hackrf_gains.to_dict().items()]
        edits.append(("sdr", "agc", False))   # HackRF has none
    elif hardware_agc is not None:
        edits.append(("sdr", "agc", bool(hardware_agc)))
    _edit_profile(profile_path, edits)


# --- device assignment, antenna and bias tee -------------------------------
DEFAULT_ANTENNA_TEXT = "（機器の既定）"
# RX port names per driver; the field also accepts any name, and the backend rejects one the
# device does not have (listing the valid ones).
KNOWN_ANTENNAS = {
    "rtlsdr": ["RX"],
    "hackrf": ["TX/RX", "RX"],
}


def read_sdr_settings(profile_path) -> dict:
    """The profile's [sdr] table, or {} if unreadable."""
    try:
        with open(profile_path, "rb") as handle:
            return dict(tomllib.load(handle).get("sdr", {}))
    except (OSError, ValueError, AttributeError):
        return {}


def write_sdr_value(profile_path, key, value) -> None:
    """Write (or clear, if value is None) one [sdr] scalar in the profile."""
    _edit_profile(profile_path, [("sdr", key, value)])


def _split_device_args(device_args):
    return [part.strip() for part in str(device_args or "").split(",") if part.strip()]


def device_serial(device_args):
    """The ``serial=`` value in the profile's device args, or None."""
    for part in _split_device_args(device_args):
        key, _, value = part.partition("=")
        if key.strip() == "serial" and value.strip():
            return value.strip()
    return None


def with_serial(device_args, serial):
    """``device_args`` with its serial replaced (or removed when ``serial`` is None).

    Other args (e.g. ``type=b200``) are kept; returns None when nothing is left.
    """
    parts = [part for part in _split_device_args(device_args) if part.partition("=")[0].strip() != "serial"]
    if serial:
        parts.append(f"serial={serial}")
    return ",".join(parts) or None


def assign_device(profile_path, serial) -> None:
    """Tie the profile to one unit by serial (None: any unit of its driver).

    The frequency calibration is per unit, so it should follow the radio.
    """
    current = read_sdr_settings(profile_path).get("device_args")
    write_sdr_value(profile_path, "device_args", with_serial(current, serial))


# --- rename / duplicate / delete ---------------------------------------------
_INVALID_NAME_CHARS = set('<>:"/\\|?*')


def profile_name_error(name, directory=None) -> str:
    """Why ``name`` cannot be used for a new profile file ('' when it can)."""
    name = name.strip()
    if not name:
        return "名前を入力してください。"
    if any(char in _INVALID_NAME_CHARS or ord(char) < 32 for char in name) or name in (".", ".."):
        return '次の文字は使えません: < > : " / \\ | ? *'
    directory = Path(directory) if directory is not None else profiles_dir()
    if (directory / f"{name}.toml").exists():
        return f"「{name}」という名前のプロファイルは既にあります。"
    return ""


def is_managed_profile(profile_path, directory=None) -> bool:
    """True for profiles stored in the profile directory (not opened from elsewhere)."""
    directory = Path(directory) if directory is not None else profiles_dir()
    return Path(profile_path).resolve().parent == directory.resolve()


def rename_profile(profile_path, new_name, directory=None) -> Path:
    error = profile_name_error(new_name, directory)
    if error:
        raise ValueError(error)
    source = Path(profile_path)
    dest = source.with_name(f"{new_name.strip()}.toml")
    source.rename(dest)
    return dest


def duplicate_profile(profile_path, new_name, directory=None) -> Path:
    """Copy any profile (also an external one) into the profile directory."""
    error = profile_name_error(new_name, directory)
    if error:
        raise ValueError(error)
    directory = Path(directory) if directory is not None else profiles_dir()
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{new_name.strip()}.toml"
    shutil.copy2(profile_path, dest)
    return dest


def delete_profile(profile_path, directory=None) -> Path:
    """Move a profile to ``<profiles>/.deleted/`` (recoverable); returns the new path."""
    import time
    directory = Path(directory) if directory is not None else profiles_dir()
    trash = directory / ".deleted"
    trash.mkdir(parents=True, exist_ok=True)
    source = Path(profile_path)
    dest = trash / f"{source.stem}-{time.strftime('%Y%m%d-%H%M%S')}.toml"
    shutil.move(str(source), dest)
    return dest
