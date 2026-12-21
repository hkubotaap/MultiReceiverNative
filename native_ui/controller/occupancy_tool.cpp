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
// controller_occupancy: stdin {channel_ids, steps: [{op: update|pause|loads|save|load, ...}]} -> {ok, steps}.
// tests/test_controller_usage.py compares it with usage_monitor.OccupancyTracker.
#include <cmath>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "occupancy_tracker.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {
json loads_json(const std::vector<ChannelLoad>& loads) {
    json out = json::array();
    for (const auto& l : loads) {
        json minutes = json::array();
        for (double v : l.minutes) minutes.push_back(std::isnan(v) ? json(nullptr) : json(v));
        out.push_back({{"channel_id", l.channel_id}, {"now", l.now}, {"average", l.average}, {"peak", l.peak}, {"low", l.low},
                       {"peak_minute", l.peak_minute ? json(*l.peak_minute) : json(nullptr)}, {"calls", l.calls}, {"noise", l.noise}, {"minutes", minutes}});
    }
    return out;
}
std::vector<std::int64_t> ids_of(const nlohmann::json& v) { return v.get<std::vector<std::int64_t>>(); }
}  // namespace

int main() {
    try {
        const nlohmann::json request = nlohmann::json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        OccupancyTracker tracker;
        tracker.reset(ids_of(request["channel_ids"]));
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "update") {
                if (step["confirmed"].is_null()) tracker.update(ids_of(step["open"]), step["now"].get<double>());
                else { const auto confirmed = ids_of(step["confirmed"]); tracker.update(ids_of(step["open"]), step["now"].get<double>(), &confirmed); }
            } else if (op == "pause") tracker.pause();
            else if (op == "loads") out["loads"] = loads_json(tracker.loads(step["now"].get<double>(), step["window"].get<int>()));
            else if (op == "save") out["ok"] = tracker.save(step["path"].get<std::string>());
            else if (op == "load") out["ok"] = tracker.load(step["path"].get<std::string>());
            else if (op == "started") { const auto at = tracker.started_at(); out["at"] = at ? json(*at) : json(nullptr); }
            steps.push_back(out);
        }
        std::cout << json{{"ok", true}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
