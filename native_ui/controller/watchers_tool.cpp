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
// controller_watchers: stdin {values, notify_frequencies, slot_frequency: [[slot, hz]...], steps: [{op: calls|health|reset, ...}]} -> {ok, steps}.
// tests/test_controller_watchers.py compares it with Controller._check_notifications / _check_health.
#include <iostream>
#include <iterator>

#include "bands.hpp"
#include "playing_levels.hpp"
#include "watchers.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {
json notices_json(const std::vector<Notice>& notices) {
    json out = json::array();
    for (const auto& n : notices)
        out.push_back({{"title", n.title}, {"body", n.body}, {"slot", n.slot ? json(*n.slot) : json(nullptr)}, {"category", n.category}, {"entries", n.entries}});
    return out;
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const json& values = request["values"];
        std::set<std::int64_t> notify;
        for (const auto& f : request["notify_frequencies"]) notify.insert(f.get<std::int64_t>());
        std::vector<std::pair<int, std::int64_t>> slot_frequency;
        for (const auto& pair : request["slot_frequency"]) slot_frequency.emplace_back(pair[0].get<int>(), pair[1].get<std::int64_t>());
        const auto labels = channel_labels(load_bands(""), slot_frequency);
        CallWatch calls;
        HealthWatch health;
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "calls") {
                std::map<int, ChannelView> channels;
                for (const auto& [id, v] : step["channels"].items()) {
                    ChannelView view;
                    view.channel_id = std::stoi(id);
                    for (const char* key : {"rx_status", "audio_status", "csm", "sacch"}) if (v.contains(key)) {
                        nlohmann::json& into = key[0] == 'r' ? view.rx_status : key[0] == 'a' ? view.audio_status : key[0] == 'c' ? view.csm : view.sacch;
                        into = nlohmann::json::parse(v[key].dump());
                    }
                    channels[view.channel_id] = view;
                }
                out["notices"] = notices_json(calls.update(channels, values, notify, slot_frequency, labels, step["now"].get<double>()));
            } else if (op == "health") {
                out["notices"] = notices_json(health.update(step["now"].get<double>(), values, step["stalled"].get<bool>(), nlohmann::json::parse(step["freq_error"].dump()), step["active"].get<bool>()));
            } else if (op == "reset") { health.reset(step["now"].get<double>()); out["notices"] = json::array(); }
            steps.push_back(out);
        }
        std::cout << json{{"ok", true}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
