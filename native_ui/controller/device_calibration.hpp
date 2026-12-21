/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// The frequency correction remembered per SDR unit (driver + serial): the C++ twin of core/rf/device_calibration.py. It is kept in
// config/device_calibration.json as ppm and turned back into Hz at the profile's own frequency. Replayed against the Python (tests/test_controller_tuner.py).
#pragma once
#include <optional>
#include <string>

#include "json.hpp"

namespace t98 {
namespace calibration {

// the store: DCR_DEVICE_CALIBRATION when set, else `default_path` ("" = none)
std::string store_path(const std::string& default_path);
std::string device_serial(const std::string& device_args);   // the serial= value, or ""
// with_saved_offset: `sdr` (the config's [sdr] table) with the unit's saved correction in Hz, when it has one
void apply_saved_offset(nlohmann::json& sdr, const std::string& default_path);
// saved_offset_hz: the unit's saved correction in Hz at the config's frequency, or none
std::optional<double> saved_offset_hz(const nlohmann::json& sdr, const std::string& default_path);
// save_offset_hz: remember `hz` (at the profile's frequency) for the unit the profile names; false when it names none. hz null forgets.
bool save_offset_hz(const nlohmann::json& sdr, const nlohmann::json& hz, const std::string& default_path);

}  // namespace calibration
}  // namespace t98
