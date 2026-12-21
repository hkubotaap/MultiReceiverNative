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
// controller_iq_capture: stdin {data_dir, rate, slot_frequency, labels, preferences, steps: [{op: set|request|status|check|tick|file, ...}]} -> {ok, steps}.
// tests/test_controller_iq_capture.py compares it with Controller._capture_status / _check_iq_trigger / _capture_tick and the capture requests.
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>

#include "iq_capture.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        Preferences preferences("", "", true);
        for (const auto& [key, value] : request["preferences"].items()) preferences.set(key, nlohmann::json::parse(value.dump()));
        IqEnv env;
        env.preferences = &preferences;
        for (const auto& pair : request["slot_frequency"]) env.slot_frequency.emplace_back(pair[0].get<int>(), pair[1].get<std::int64_t>());
        for (const auto& [slot, label] : request["labels"].items()) env.labels[std::stoi(slot)] = label.get<std::string>();
        env.data_dir = request["data_dir"].get<std::string>();
        if (!request["rate"].is_null()) env.rate = request["rate"].get<double>();
        env.running = env.session_ready = true;
        bool accept = true;
        json calls = json::array();
        env.capture_iq = [&](const std::string& path, double seconds) { calls.push_back({{"path", path}, {"seconds", seconds}}); return accept; };
        IqCapture capture;
        std::string message;
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            json out = {{"op", op}};
            if (op == "set") {
                env.running = step["running"].get<bool>();
                env.session_ready = step["session_ready"].get<bool>();
                env.iq_manual = step["iq_manual"].get<bool>();
                env.iq_trigger = step["iq_trigger"].get<bool>();
                accept = step["accept"].get<bool>();
            } else if (op == "request") {
                message.clear();
                try { out["handled"] = capture.apply(step["request"]["action"].get<std::string>(), nlohmann::json::parse(step["request"].dump()), env, message); out["error"] = nullptr; }
                catch (const std::exception& e) { out["error"] = e.what(); }
                out["message"] = message;
            } else if (op == "status") {
                out["status"] = capture.status(env);
            } else if (op == "check") {
                std::map<int, ChannelView> channels;
                for (const auto& [id, v] : step["channels"].items()) {
                    ChannelView view;
                    view.channel_id = std::stoi(id);
                    if (v.contains("rx_status")) view.rx_status = nlohmann::json::parse(v["rx_status"].dump());
                    if (v.contains("sacch")) view.sacch = nlohmann::json::parse(v["sacch"].dump());
                    if (v.contains("csm")) view.csm = nlohmann::json::parse(v["csm"].dump());
                    channels[view.channel_id] = view;
                }
                out["started"] = capture.check_trigger(channels, step["now"].get<double>(), env);
            } else if (op == "tick") {
                message.clear();
                out["changed"] = env.session_ready && capture.tick(nlohmann::json::parse(step["state"].dump()), message);   // no stack: nothing to read
                out["message"] = message;
            } else if (op == "file") {   // a captured file to prune later
                const auto path = std::filesystem::u8path(env.data_dir) / "iq_capture" / step["name"].get<std::string>();
                std::filesystem::create_directories(path.parent_path());
                std::ofstream(path, std::ios::binary) << "x";
            }
            out["active"] = capture.active;
            out["text"] = capture.text;
            out["last"] = capture.trigger_last;
            out["dirty"] = capture.trigger_dirty;
            steps.push_back(out);
        }
        std::vector<std::string> files;
        std::error_code ec;
        for (const auto& entry : std::filesystem::directory_iterator(std::filesystem::u8path(env.data_dir) / "iq_capture", ec)) files.push_back(entry.path().filename().string());
        std::sort(files.begin(), files.end());
        std::cout << json{{"ok", true}, {"steps", steps}, {"calls", calls}, {"files", files}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
