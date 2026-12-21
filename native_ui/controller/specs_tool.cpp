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
// controller_specs: reads {"options": {...}, "marker": "..."} on stdin and prints the plan (after apply_start when a marker is given)
#include <windows.h>

#include <iostream>
#include <iterator>
#include <string>

#include "json.hpp"
#include "stack_specs.hpp"

namespace {
std::wstring wide(const std::string& s) {
    if (s.empty()) return L"";
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &out[0], n);
    return out;
}
std::string narrow(const std::wstring& s) {
    if (s.empty()) return "";
    const int n = WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &out[0], n, nullptr, nullptr);
    return out;
}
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
    std::string error;
    auto plan = t98::resolve_stack(options, &error);
    nlohmann::json out = nlohmann::json::object();
    if (!plan) { out["error"] = error; std::cout << out.dump() << std::endl; return 0; }
    if (request.contains("marker")) t98::apply_start(options, *plan, request["marker"]);
    out["processes"] = nlohmann::json::array();
    for (const auto& p : plan->processes)
        out["processes"].push_back({{"name", p.name}, {"python_executable", narrow(p.python_executable)}, {"script", narrow(p.script_path)},
                                    {"args", p.args}, {"environment", p.environment}, {"native", p.native}});
    out["status_socket"] = plan->status_socket;
    out["control_socket"] = plan->control_socket;
    out["include_secret"] = plan->include_secret;
    out["service_python"] = narrow(plan->service_python);
    out["backend_python"] = narrow(plan->backend_python);
    out["rf_ipc_environment"] = nlohmann::json::object();
    for (const auto& item : plan->rf_ipc_environment) out["rf_ipc_environment"][item.first] = item.second;
    std::cout << out.dump() << std::endl;
    return 0;
}
