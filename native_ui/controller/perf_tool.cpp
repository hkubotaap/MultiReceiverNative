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
// controller_perf: stdin {tick, audio_log, stall_log, steps: [{op: update|append|reset, ...}]} -> {ok, steps, history, rows, events}.
// The CPU samples are given (cpu: [[role, percent]...]) so the replay is exact. tests/test_controller_perf.py compares it with app/perf_monitor.PerfMonitor.
#include <cmath>
#include <fstream>
#include <iostream>
#include <iterator>

#include "perf_monitor.hpp"

using json = nlohmann::ordered_json;
using namespace t98::perf;

namespace {
json item_json(const std::optional<Item>& item) {
    if (!item) return nullptr;
    return {{"level", level_name(item->level)}, {"value", item->value}, {"detail", item->detail}, {"word", item->word}};
}
json snapshot_json(const Snapshot& s) {
    json roles = json::array();
    for (const auto& [k, v] : s.cpu_roles) roles.push_back(json::array({k, v}));
    const auto cause = PerfMonitor::cause(s);
    return {{"rf", item_json(s.rf)}, {"audio", item_json(s.audio)}, {"cpu", item_json(s.cpu)}, {"gui", item_json(s.gui)}, {"quality", item_json(s.quality)},
            {"load", item_json(s.load)}, {"rf_ratio", s.rf_ratio ? json(*s.rf_ratio) : json(nullptr)}, {"cpu_total", s.cpu_total ? json(*s.cpu_total) : json(nullptr)},
            {"cpu_roles", roles}, {"diagnosis", s.diagnosis}, {"level", level_name(s.level())}, {"cause", json::array({cause.first, cause.second})}};
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        CpuSample next_cpu;
        auto sampler = [&](const std::optional<std::map<std::string, std::uint32_t>>&) { return next_cpu; };
        PerfMonitor monitor(request["tick"].get<double>(), sampler, std::filesystem::u8path(request["audio_log"].get<std::string>()),
                            std::filesystem::u8path(request["stall_log"].get<std::string>()));
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "update") {
                next_cpu.clear();
                for (const auto& pair : step["cpu"]) next_cpu.emplace_back(pair[0].get<std::string>(), pair[1].get<double>());
                Timing timing;
                for (const auto& item : step["timing"]) timing.emplace_back(item[0].get<std::string>(), std::make_pair(item[1].get<double>(), json::parse(item[2].dump())));
                std::map<int, nlohmann::json> channels;
                for (const auto& [id, snapshot] : step["channels"].items()) channels[std::stoi(id)] = nlohmann::json::parse(snapshot.dump());
                const double now = step["now"].get<double>();
                const Snapshot snapshot = monitor.update(now, nlohmann::json::parse(step["spectrum"].dump()), step["running"].get<bool>(), std::nullopt, timing, channels);
                out["snapshot"] = snapshot_json(snapshot);
                out["alert"] = monitor.alert(now, snapshot);
                out["quality_alert"] = monitor.quality_alert(now, snapshot);
            } else if (op == "append") {
                std::ofstream file(std::filesystem::u8path(request["audio_log"].get<std::string>()), std::ios::binary | std::ios::app);
                const std::string text = step["text"].get<std::string>();
                file.write(text.data(), static_cast<std::streamsize>(text.size()));
            } else if (op == "reset") monitor.reset();
            steps.push_back(out);
        }
        json history = json::array();
        for (const auto& [at, rf, cpu, backend] : monitor.history)
            history.push_back(json::array({at, rf ? json(*rf) : json(nullptr), cpu ? json(*cpu) : json(nullptr), backend ? json(*backend) : json(nullptr)}));
        json rows = json::array();
        for (const auto& r : monitor.breakdown.rows())
            rows.push_back(json::array({r.label, r.lag, r.gc, r.slowest ? json::array({r.slowest->first, r.slowest->second}) : json(nullptr), r.extra}));
        json events = json::array(), audio = json::array();
        for (const auto& [at, text] : monitor.breakdown.events) events.push_back(text);
        for (const auto& e : monitor.audio.events) audio.push_back(json::array({e.at, e.line}));
        std::cout << json{{"ok", true}, {"steps", steps}, {"history", history}, {"rows", rows}, {"events", events}, {"audio_events", audio},
                          {"audio_received", monitor.audio.received}, {"stall_received", monitor.breakdown.received}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
