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
// The profile files (app/profile_store.py: create_profile, profile_name_error, is_managed_profile, rename_profile, duplicate_profile, delete_profile,
// assign_device, with_serial) and the device presets (app/config_preview.py: list_device_presets). Replayed against the Python (tests/test_controller_profile_files.py).
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace profile_files {

struct DevicePreset { std::string path, name, description; };
std::vector<DevicePreset> list_device_presets(const std::string& devices_dir);

// the serial= value of the profile's device args (null when none)
std::optional<std::string> device_serial(const std::string& device_args);
// device_args with its serial replaced (removed when serial is empty); null when nothing is left
nlohmann::json with_serial(const std::string& device_args, const std::optional<std::string>& serial);

// why `name` cannot be a new profile's name ('' when it can)
std::string name_error(const std::string& name, const std::string& directory);
bool is_managed(const std::string& profile, const std::string& directory);

// each returns the new path; throws std::runtime_error with a message of the Python's kind when the file system refuses
std::string create(const std::string& template_path, const std::string& name, const std::string& directory);   // FileExistsError: "exists"
std::string rename(const std::string& profile, const std::string& new_name, const std::string& directory);
std::string duplicate(const std::string& profile, const std::string& new_name, const std::string& directory);
std::string remove(const std::string& profile, const std::string& directory);   // moved to <profiles>/.deleted/
// ties the profile to one unit by serial (none: any unit of its driver)
void assign_device(const std::string& profile, const std::optional<std::string>& serial);

}  // namespace profile_files
}  // namespace t98
