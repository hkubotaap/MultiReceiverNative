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
// The controller status (the JSON the window reads) for the parts the native controller owns: state, selection, gains, volume, roles,
// process chips, view settings, power and the static tables. The other keys of the Python status (audio settings, usage, perf, patrol,
// IQ capture, ...) belong to feature stages and are not produced here. Compared with Controller._publish_status by test_controller_status.py.
#pragma once
#include <optional>
#include <set>
#include <string>
#include <vector>

#include "audio_settings.hpp"
#include "bands.hpp"

namespace t98 {

// The part of Controller._configure that depends on the profile and the band.
struct ConfiguredState {
    std::string band;          // '' when the requested band is unknown
    nlohmann::json config;
    std::vector<ChannelInfo> channels;   // slot_id, channel_number, group, frequency_hz (generated for an unknown raster)
    double gain = 0, squelch = 0;
    bool auto_gain = false, hardware_agc = false;
    nlohmann::json hackrf = nullptr;
    std::string plan;          // key of the plan band, '' for none
    std::string profile_error; // set when the profile file is missing (the profile is cleared)
    std::string profile;       // the profile actually used
    nlohmann::json profile_config = nullptr;   // the profile's configuration before the band is applied (null without a profile)
    nlohmann::json sdr_settings = nlohmann::json::object();   // the profile's raw [sdr] table (app.profile_store.read_sdr_settings)
};
// Throws std::runtime_error when the profile cannot be read (Python: ValueError / OSError).
// calibration_path: where the per-unit frequency corrections are kept ("" = only DCR_DEVICE_CALIBRATION)
ConfiguredState configure_state(const std::string& profile, const std::string& band, const std::string& custom_bands, const std::string& calibration_path = "");

struct ChipSource {
    std::string name, state, detail, script_name;
    std::optional<std::int64_t> pid;
    double silent_seconds = 0;
};
nlohmann::ordered_json process_chip(const ChipSource& view);

// {str(slot): round(frequency)} of the raster the configuration starts, in slot order (channel_frequencies)
std::vector<std::pair<int, std::int64_t>> raster_frequencies(const nlohmann::json& config);

struct ProfileEntry { std::string name, path; };
// list_profiles(directory) sorted like Path.glob + sorted(); the current profile is appended when it is a file outside the list
std::vector<ProfileEntry> list_profiles(const std::string& directory, const std::string& current_profile);

struct StatusInputs {
    std::string state = "stopped", error, profile, band, message, custom_bands;
    bool mock = false, has_data = false;
    bool prevent_sleep = true, power_active = false;
    std::string power_error;
    std::vector<ProfileEntry> profiles;
    ConfiguredState configured;
    std::vector<ChipSource> processes;
    int volume = 100;
    bool voice_output = true;
    std::vector<std::pair<int, std::int64_t>> slot_frequency;   // channel order
    std::set<std::int64_t> roles[5];                              // exclude mute solo priority notify
    nlohmann::json view_preferences;                              // the controller preferences (name -> value)
    nlohmann::ordered_json playing_levels = nlohmann::ordered_json::array();
    std::string spectrum_note;
    nlohmann::ordered_json extra = nlohmann::ordered_json::object();
};

// the request names Controller._apply handles in Python (generated with the static tables)
const nlohmann::json& static_python_actions();

nlohmann::ordered_json build_core_status(const StatusInputs& in);
nlohmann::ordered_json view_preferences(const nlohmann::json& preferences);   // _view_preferences

}  // namespace t98
