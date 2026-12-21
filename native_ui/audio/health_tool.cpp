/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_health_tool: stdin {"path", "interval", "heartbeat", "cpu": {...}, "steps": [{"op": "arrival"|"ran_dry"|"delivery"|"collect"|"append", ...}]} -> {"lines": [text|null per collect]}.
// The sampler returns {} on its first call and `cpu` after that (as the fake sampler of tests/test_audio_health_log.py). tests/test_audio_health_native.py compares it with core.audio.health_log.AudioHealthLog.
#include <iostream>
#include <iterator>

#include "health_log.hpp"
#include "json.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        int calls = 0;
        std::map<std::string, double> cpu;
        for (const auto& [role, value] : request["cpu"].items()) cpu[role] = value.get<double>();
        HealthLog log(request["path"].get<std::string>(), request["interval"].get<double>(), request["heartbeat"].get<double>(), [&] { return ++calls > 1 ? cpu : std::map<std::string, double>{}; });
        json lines = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"];
            if (op == "arrival") log.arrival(step["channel"].get<int>(), step["missed"].get<long long>(), step["in_buffer"].get<bool>(), step["now"].get<double>(), step["rf_gap"].is_null() ? std::nullopt : std::optional<double>(step["rf_gap"].get<double>()));
            else if (op == "ran_dry") log.ran_dry(step["channel"].get<int>(), step["now"].get<double>());
            else if (op == "delivery") log.delivery(step["seconds"].get<double>());
            else if (op == "append") log.append(step["line"].get<std::string>());
            else { const auto line = log.collect(step["now"].get<double>(), step["underflows"].get<long long>(), step["trims"].get<long long>()); lines.push_back(line ? json(*line) : json(nullptr)); }
        }
        std::cout << json{{"ok", true}, {"lines", lines}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
