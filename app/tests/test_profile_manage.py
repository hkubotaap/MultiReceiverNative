# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.profile_store import (assign_device, delete_profile, device_serial, duplicate_profile,
                               is_managed_profile, profile_name_error, read_sdr_settings,
                               rename_profile, with_serial, write_sdr_value)

TEMPLATE = '# HackRF One\n[sdr]\ndriver = "hackrf"\nsample_rate = 2000000\nfreq_err_offset = 1460\n'


def make_profile(directory, name="unit", text=TEMPLATE):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_serial_is_replaced_without_touching_other_device_args():
    assert device_serial("type=b200, serial=ABC") == "ABC"
    assert device_serial("") is None and device_serial(None) is None
    assert with_serial("type=b200", "X1") == "type=b200,serial=X1"
    assert with_serial("serial=OLD,type=b200", "NEW") == "type=b200,serial=NEW"
    assert with_serial("serial=OLD", None) is None


def test_assign_device_writes_and_clears_the_serial(tmp_path):
    path = make_profile(tmp_path)
    assign_device(path, "57b864de")
    assert read_sdr_settings(path)["device_args"] == "serial=57b864de"
    assert "# HackRF One" in path.read_text(encoding="utf-8")       # comments survive
    assign_device(path, None)
    assert "device_args" not in read_sdr_settings(path)


def test_antenna_and_bias_tee_round_trip(tmp_path):
    path = make_profile(tmp_path)
    write_sdr_value(path, "antenna", "TX/RX")
    write_sdr_value(path, "bias_tee", True)
    from core.rf.backend_config import load_config_file
    config = load_config_file(path).sdr
    assert config.antenna == "TX/RX" and config.bias_tee is True
    write_sdr_value(path, "antenna", None)
    assert load_config_file(path).sdr.antenna is None


def test_rename_duplicate_and_delete_keep_a_recoverable_copy(tmp_path):
    path = make_profile(tmp_path)
    assert profile_name_error("unit", tmp_path)                       # taken
    assert profile_name_error("a/b", tmp_path) and profile_name_error("  ", tmp_path)
    assert profile_name_error("新しい名前", tmp_path) == ""
    renamed = rename_profile(path, "main", tmp_path)
    assert renamed == tmp_path / "main.toml" and not path.exists()
    copy = duplicate_profile(renamed, "spare", tmp_path)
    assert copy.read_text(encoding="utf-8") == renamed.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        duplicate_profile(renamed, "spare", tmp_path)
    moved = delete_profile(copy, tmp_path)
    assert not copy.exists() and moved.parent == tmp_path / ".deleted"
    assert moved.read_text(encoding="utf-8") == TEMPLATE
    assert sorted(p.name for p in tmp_path.glob("*.toml")) == ["main.toml"]   # hidden from the list


def test_external_profiles_are_not_managed(tmp_path):
    inside = make_profile(tmp_path / "profiles")
    outside = make_profile(tmp_path / "elsewhere")
    assert is_managed_profile(inside, tmp_path / "profiles")
    assert not is_managed_profile(outside, tmp_path / "profiles")
