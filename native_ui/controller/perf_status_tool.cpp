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
// controller_perf_status: stdin {audio_log, stall_log, running, steps: [{op: tick|status|request, ...}]} -> {ok, steps}.
// tests/test_controller_perf.py compares it with Controller._perf_tick / _perf_status / the perf request.
#include <fstream>
#include <iostream>
#include <iterator>

#include "perf_session.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        Preferences preferences("", "", true);
        perf::CpuSample next_cpu;
        PerfSession session(preferences, [&](const std::optional<std::map<std::string, std::uint32_t>>&) { return next_cpu; },
                            std::filesystem::u8path(request["audio_log"].get<std::string>()), std::filesystem::u8path(request["stall_log"].get<std::string>()));
        json steps = json::array();
        bool running = request.value("running", true);
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "tick") {
                next_cpu.clear();
                for (const auto& pair : step["cpu"]) next_cpu.emplace_back(pair[0].get<std::string>(), pair[1].get<double>());
                perf::Timing timing;
                for (const auto& item : step["timing"]) timing.emplace_back(item[0].get<std::string>(), std::make_pair(item[1].get<double>(), json::parse(item[2].dump())));
                std::map<int, nlohmann::json> channels;
                for (const auto& [id, snapshot] : step["channels"].items()) channels[std::stoi(id)] = nlohmann::json::parse(snapshot.dump());
                json notices = json::array();
                out["measured"] = session.tick(step["now"].get<double>(), nlohmann::json::parse(step["spectrum"].dump()), timing, channels, {},
                                               [&](const std::string& title, const std::string& body, const std::string& category) {
                                                   notices.push_back({{"title", title}, {"body", body}, {"category", category}});
                                               });
                out["notices"] = notices;
            } else if (op == "status") {
                out["status"] = session.status(step["now"].get<double>(), running);
            } else if (op == "request") {
                try { session.apply(nlohmann::json::parse(step["request"].dump())); out["error"] = nullptr; }
                catch (const std::exception& e) { out["error"] = e.what(); }
            } else if (op == "append") {
                std::ofstream file(std::filesystem::u8path(request["audio_log"].get<std::string>()), std::ios::binary | std::ios::app);
                const std::string text = step["text"].get<std::string>();
                file.write(text.data(), static_cast<std::streamsize>(text.size()));
            } else if (op == "running") running = step["value"].get<bool>();
            steps.push_back(out);
        }
        std::cout << json{{"ok", true}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
