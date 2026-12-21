/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_settings_tool: stdin {"path", "record_dir", "repo_root", "steps": [{"now", "file": text|null, "csv": text|null, "queries": [{"quality": {...}, "channel_id": n}]}]} -> {"steps": [{"values", "keys", "key_for": [...]}]}.
// tests/test_audio_settings_native.py compares it with core.audio.recordings.AudioSettings.
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>

#include "service_settings.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string path = request["path"];
        ServiceSettings settings(path, request["record_dir"].get<std::string>(), request["repo_root"].get<std::string>());
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            if (step["file"].is_string()) { std::ofstream(t98::P(path), std::ios::binary) << step["file"].get<std::string>(); } else { std::error_code ec; std::filesystem::remove(t98::P(path), ec); }
            const std::string data_dir = settings.values()["data_dir"];
            const auto csv = std::filesystem::path(t98::P(data_dir)) / "manual_keys.csv";
            std::filesystem::create_directories(csv.parent_path());
            if (step["csv"].is_string()) { std::ofstream(csv, std::ios::binary) << step["csv"].get<std::string>(); } else { std::error_code ec; std::filesystem::remove(csv, ec); }
            const json& values = settings.poll(step["now"].get<double>());
            json queries = json::array();
            for (const auto& q : step["queries"]) queries.push_back(settings.key_for(q["quality"], q["channel_id"].get<int>()));
            auto keys_of = [](const std::map<std::string, int>& m) { json o = json::object(); for (const auto& [k, v] : m) o[k] = v; return o; };
            steps.push_back({{"values", values}, {"keys", {{"csm", keys_of(settings.keys().by_csm)}, {"frequency", keys_of(settings.keys().by_frequency)}, {"user", keys_of(settings.keys().by_user)}}}, {"key_for", queries}});
        }
        std::cout << json{{"ok", true}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
