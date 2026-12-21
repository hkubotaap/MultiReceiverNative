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
// The 音声・録音 options without the window (core/ui/audio_options.py with the normalisers of core.audio.recordings and core.audio.listening_enhance):
// how a stored audio_settings.json value is read and how a number from the window is checked. Replayed against the Python (tests/test_controller_audio_options.py).
#pragma once
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace audio_options {

using Json = nlohmann::ordered_json;

// Python's int() / float() / truthiness of a stored JSON value
std::optional<long long> py_int(const Json& value);
bool py_truthy(const Json& value);

const std::vector<std::string>& check_names();            // CHECKS in the order of the tab
bool check_value(const Json& values, const std::string& name);
Json check_enabled(const Json& values);                   // {name: bool}
bool is_field(const std::string& name);
const std::vector<std::string>& field_names();
Json field_value(const Json& values, const std::string& name);
Json parse_field(const std::string& name, const Json& value);   // throws std::runtime_error (ValueError)
std::string playback_buffer_text(long long frames);
std::pair<std::string, std::string> notify_lists(const Json& values);     // csms, user codes as "a, b"
Json listen_extras(const Json& values);
std::string clean_speed(const Json& raw);
const std::vector<std::string>& tone_keys();

// notification sounds
bool is_category(const std::string& name);
std::pair<std::string, std::string> sound_keys(const std::string& category);   // throws on an unknown category
std::pair<std::string, std::string> notification_sound(const Json& values, const std::string& category = "call", const std::vector<std::string>& entries = {});
Json notification_entries(const Json& values);
Json notification_sound_overrides(const Json& values);                    // {category: {"kind","file"}}
std::pair<std::string, std::string> parse_notification_sound(const Json& kind, const Json& filename, bool allow_inherit);

}  // namespace audio_options
}  // namespace t98
