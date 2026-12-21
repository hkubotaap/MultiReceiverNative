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
// controller_status: stdin {repo_root, profile, band, profile_dir, preferences, audio_path, state, error, message, has_data, mock,
// processes: [...], playing_levels: [...], spectrum_note} -> the core status (ordered JSON).
#include <iostream>
#include <iterator>

#include "status_core.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const nlohmann::json prefs = nlohmann::json::parse(request.value("preferences", json::object()).dump());
        const std::string custom = request.value("custom_bands", "");
        StatusInputs in;
        in.configured = configure_state(request.value("profile", ""), request.value("band", ""), custom);
        in.profile = in.configured.profile;
        in.band = in.configured.band;
        in.custom_bands = custom;
        in.state = request.value("state", "stopped");
        in.error = request.value("error", in.configured.profile_error);
        in.message = request.value("message", "");
        in.mock = request.value("mock", false);
        in.has_data = request.value("has_data", false);
        in.profiles = list_profiles(request.value("profile_dir", ""), in.profile);
        const auto lower = [](std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; };
        if (prefs.contains("power/prevent_sleep")) { const auto& v = prefs["power/prevent_sleep"]; const std::string t = v.is_string() ? lower(v.get<std::string>()) : v.is_boolean() ? (v.get<bool>() ? "true" : "false") : v.dump(); in.prevent_sleep = t == "true" || t == "1"; }
        AudioSettingsFile audio(request["repo_root"], "data", "", request.value("audio_path", ""));
        in.volume = audio.volume();
        in.voice_output = audio.voice_output();
        in.slot_frequency = raster_frequencies(nlohmann::json::parse(in.configured.config.dump()));
        const char* names[] = {"exclude", "mute", "solo", "priority", "notify"};
        for (int i = 0; i < 5; ++i) in.roles[i] = audio.role(names[i]);
        in.view_preferences = prefs;
        for (const auto& p : request.value("processes", json::array())) {
            ChipSource v;
            v.name = p["name"]; v.state = p["state"]; v.detail = p.value("detail", ""); v.script_name = p.value("script_name", "");
            if (!p["pid"].is_null()) v.pid = p["pid"].get<std::int64_t>();
            v.silent_seconds = p.value("silent_seconds", 0.0);
            in.processes.push_back(v);
        }
        in.playing_levels = request.value("playing_levels", json::array());
        in.spectrum_note = request.value("spectrum_note", "");
        std::cout << json{{"ok", true}, {"status", build_core_status(in)}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
