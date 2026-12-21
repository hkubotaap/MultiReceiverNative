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
// controller_audio_settings: stdin {"repo_root", "record_dir", "record_dir_mode", "path", "custom_bands", "ops": [...]} -> the final state.
// ops: {"op": "set_role", "frequencies": [...], "role", "enabled"} | {"op": "clear_role", "role"} | {"op": "update", "changes": {...}, "remove": [...]}
//    | {"op": "configure", "profile", "band"} | {"op": "reload"}
#include <iostream>
#include <iterator>

#include "audio_settings.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        AudioSettingsFile file(request["repo_root"], request.value("record_dir", "data"), request.value("record_dir_mode", ""), request.value("path", ""));
        json results = json::array();
        for (const auto& op : request["ops"]) {
            const std::string kind = op["op"];
            if (kind == "set_role") {
                std::vector<std::int64_t> frequencies;
                for (const auto& f : op["frequencies"]) frequencies.push_back(f.get<std::int64_t>());
                results.push_back(file.set_role(frequencies, op["role"], op["enabled"]));
            } else if (kind == "clear_role") { file.clear_role(op["role"]); results.push_back(nullptr); }
            else if (kind == "update") {
                std::vector<std::string> remove;
                for (const auto& r : op.value("remove", json::array())) remove.push_back(r);
                file.update(op["changes"], remove);
                results.push_back(nullptr);
            } else if (kind == "configure") { file.configure_backend(op.value("profile", ""), op.value("band", ""), request.value("custom_bands", "")); results.push_back(nullptr); }
            else if (kind == "reload") { file.reload(); results.push_back(nullptr); }
        }
        json roles = json::object();
        for (const char* r : {"exclude", "mute", "solo", "priority", "notify"}) roles[r] = file.role(r);
        std::cout << json{{"ok", true}, {"values", json::parse(file.values().dump())}, {"keys", [&] { json k = json::array(); for (const auto& [key, v] : file.values().items()) k.push_back(key); return k; }()},
                          {"volume", file.volume()}, {"voice_output", file.voice_output()}, {"roles", roles}, {"path", file.path()},
                          {"data_dir", file.data_dir()}, {"service_args", file.service_args()}, {"results", results}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
