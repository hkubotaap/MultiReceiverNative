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
// controller_eye: stdin {raster, labels, preferences, steps: [{op: set|request|status|tick, ...}]} -> {ok, steps, calls}. tests/test_controller_eye.py compares it with Controller._eye_*.
#include <iostream>
#include <iterator>

#include "eye_pattern.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

static std::string hex(const std::string& bytes) {
    static const char* d = "0123456789abcdef";
    std::string out;
    for (unsigned char c : bytes) { out += d[c >> 4]; out += d[c & 15]; }
    return out;
}

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        Preferences preferences("", "", true);
        for (const auto& [key, value] : request["preferences"].items()) preferences.set(key, nlohmann::json::parse(value.dump()));
        EyeEnv env;
        env.preferences = &preferences;
        for (const auto& pair : request["raster"]) env.raster.emplace_back(pair[0].get<int>(), pair[1].get<std::int64_t>());
        for (const auto& [slot, label] : request["labels"].items()) env.labels[std::stoi(slot)] = label.get<std::string>();
        env.state = "running";
        env.has_supervisor = true;
        bool accept = true;
        json sent = json::array();
        env.set_eye_channels = [&](const std::vector<double>& channels, bool idle) { sent.push_back({{"channels", channels}, {"idle", idle}}); return accept; };
        EyePattern eye;
        std::map<int, std::pair<long, nlohmann::json>> last_eyes;
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "set") {
                env.state = step["state"].get<std::string>();
                env.has_supervisor = step["supervisor"].get<bool>();
                accept = step["accept"].get<bool>();
                env.receiving.clear();
                for (const auto& pair : step["receiving"]) env.receiving.emplace_back(pair[0].get<int>(), pair[1].get<bool>());
                preferences.set("rf_mode", step["rf_mode"].get<std::string>());
            } else if (op == "request") {
                try {
                    std::string body;
                    eye.apply(nlohmann::json::parse(step["request"].dump()), env, env.has_supervisor ? last_eyes : std::map<int, std::pair<long, nlohmann::json>>(), &body);
                    out["error"] = nullptr;
                    out["body"] = body.empty() ? json(nullptr) : json(hex(body));
                } catch (const std::exception& e) { out["error"] = e.what(); }
            } else if (op == "status") {
                out["status"] = eye.status(env);
            } else if (op == "tick") {
                std::map<int, std::pair<long, nlohmann::json>> eyes;
                for (const auto& item : step["eyes"]) eyes[item[0].get<int>()] = {item[1].get<long>(), nlohmann::json::parse(item[2].dump())};
                if (env.has_supervisor) last_eyes = eyes;
                const auto body = eye.tick(env, env.has_supervisor ? eyes : std::map<int, std::pair<long, nlohmann::json>>());
                out["body"] = body ? json(hex(*body)) : json(nullptr);
            } else if (op == "start") eye.session_started();
            steps.push_back(out);
        }
        std::cout << json{{"ok", true}, {"steps", steps}, {"sent", sent}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
