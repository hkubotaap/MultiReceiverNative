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
// Editing scalars of a device profile in place, keeping every other line and comment (app.profile_store: write_squelch_threshold,
// write_gain_settings, _edit_profile). The line editing is the C of native_ui/src/settings_toml.c; the value text is _format_scalar.
#pragma once
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {

// _format_scalar: bool -> true / false, an integral float -> its integer, other numbers -> Python's str(), text -> Python's repr (quotes)
std::string format_toml_scalar(const nlohmann::json& value);

struct ProfileEdit { std::string section, key; nlohmann::json value; };   // value null: remove the key
// Throws std::runtime_error when the file cannot be read, is not UTF-8 or cannot be written.
void edit_profile(const std::string& path, const std::vector<ProfileEdit>& edits);

void write_squelch_threshold(const std::string& path, const nlohmann::json& value);
// hackrf: null or {"lna", "vga", "amp"}; hardware_agc: null (not given) or a bool
void write_gain_settings(const std::string& path, bool auto_gain, double tuner_gain, const nlohmann::json& hackrf, const nlohmann::json& hardware_agc);

}  // namespace t98
