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
// controller_stack: runs a Supervisor for a while and reports what it saw (the tests' and the live check's driver).
// stdin: {"options": {...as controller_specs...}, "hooks": {...}, "duration": seconds, "actions": [{"at": s, "do": "squelch", "value": -95}, ...]}
// stdout: one JSON line per second {"t", "states", "channels", "packets"...} and a last {"stopped_in": s, "exit_message": ...}
#include <windows.h>

#include <chrono>
#include <iostream>
#include <iterator>
#include <string>

#include "json.hpp"
#include "supervisor.hpp"

namespace {
std::wstring wide(const std::string& s) {
    if (s.empty()) return L"";
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &out[0], n);
    return out;
}
double now() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
}  // namespace

int main() {
    SetConsoleOutputCP(CP_UTF8);
    const std::string text((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
    const nlohmann::json request = nlohmann::json::parse(text, nullptr, false);
    if (!request.is_object()) return 2;
    const auto& o = request["options"];
    t98::StackOptions options;
    options.repo_root = wide(o["repo_root"]);
    options.services_only = o.value("services_only", false);
    for (const auto& a : o.value("backend_args", nlohmann::json::array())) options.backend_args.push_back(a);
    for (const auto& a : o.value("audio_args", nlohmann::json::array())) options.audio_args.push_back(a);
    if (o.contains("service_python")) options.service_python = wide(o["service_python"]);
    if (o.contains("backend_python")) options.backend_python = wide(o["backend_python"]);
    options.no_secret = o.value("no_secret", false);
    options.rf_mode = o.value("rf_mode", "local");
    options.rf_token = o.value("rf_token", "");
    t98::SupervisorHooks hooks;
    if (request.contains("hooks")) {
        const auto& h = request["hooks"];
        if (h.contains("processes")) {
            std::vector<t98::StackProcess> processes;
            for (const auto& p : h["processes"]) {
                t98::StackProcess process;
                process.name = p["name"];
                process.python_executable = wide(p["program"]);
                process.script_path = wide(p.value("script", p["program"].get<std::string>()));
                process.native = p.value("native", false);
                for (const auto& a : p.value("args", nlohmann::json::array())) process.args.push_back(a);
                processes.push_back(process);
            }
            hooks.processes = processes;
        }
        if (h.contains("rf_program")) hooks.rf_program = wide(h["rf_program"]);
        for (const auto& a : h.value("rf_program_prefix", nlohmann::json::array())) hooks.rf_program_prefix.push_back(wide(a));
        hooks.audio_stop_timeout_ms = h.value("audio_stop_timeout_ms", 40000);
        hooks.backend_stop_timeout_ms = h.value("backend_stop_timeout_ms", 10000);
        hooks.stall_seconds = h.value("stall_seconds", 5.0);
        if (h.contains("status_socket")) hooks.status_socket = h["status_socket"].get<std::string>();
        if (h.contains("control_socket")) hooks.control_socket = h["control_socket"].get<std::string>();
    }
    t98::Supervisor supervisor(options, hooks);
    std::string error;
    if (!supervisor.start(&error)) { std::cout << nlohmann::json{{"error", error}}.dump() << std::endl; return 0; }
    const double begin = now();
    const double duration = request.value("duration", 5.0);
    std::vector<bool> done(request.value("actions", nlohmann::json::array()).size(), false);
    double next_report = begin;
    while (now() - begin < duration) {
        supervisor.poll(50);
        for (std::size_t i = 0; i < done.size(); ++i) {
            const auto& action = request["actions"][i];
            if (done[i] || now() - begin < action.value("at", 0.0)) continue;
            done[i] = true;
            const std::string what = action["do"];
            bool ok = false;
            if (what == "squelch") ok = supervisor.set_squelch(action["value"]);
            else if (what == "gain") ok = supervisor.set_gain(action["auto"], action["value"], action.value("hardware_agc", true));
            else if (what == "band") {
                std::vector<std::string> args;
                for (const auto& a : action.value("backend_args", nlohmann::json::array())) args.push_back(a);
                ok = supervisor.set_band(action["center_hz"], action["channels"], args);
            } else if (what == "iq_capture") ok = supervisor.capture_iq(action["path"], action["seconds"]);
            std::cout << nlohmann::json{{"action", what}, {"ok", ok}}.dump() << std::endl;
        }
        if (now() >= next_report || !supervisor.exit_message().empty()) {
            next_report += 1.0;
            nlohmann::json report = {{"t", now() - begin}, {"states", nlohmann::json::object()}, {"channels", supervisor.aggregator().channels.size()},
                                     {"has_spectrum", !supervisor.aggregator().spectrum.is_null()}, {"exit", supervisor.exit_message()}};
            for (const auto& v : supervisor.aggregator().process_views) report["states"][v.name] = {{"state", v.state}, {"detail", v.detail}, {"pid", v.pid ? nlohmann::json(*v.pid) : nlohmann::json(nullptr)}, {"python_executable", v.python_executable}, {"script_name", v.script_name}};
            if (!supervisor.aggregator().channels.empty()) {
                const auto& c = supervisor.aggregator().channels.begin()->second;
                report["first_channel"] = {{"id", c.channel_id}, {"rx", c.rx_status}, {"csm", c.csm}};
            }
            std::cout << report.dump() << std::endl;
        }
        if (!supervisor.exit_message().empty() && request.value("stop_on_exit", true)) break;
    }
    const std::string exit_message = supervisor.exit_message();
    const double stop_begin = now();
    supervisor.stop();
    std::cout << nlohmann::json{{"stopped_in", now() - stop_begin}, {"exit_message", exit_message}, {"exit_code", supervisor.exit_code()}}.dump() << std::endl;
    return 0;
}
