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
// controller_process <command>  (all input as one JSON object on stdin, output one JSON object)
//   {"op":"spawn","program":..,"args":[..],"cwd":..,"env":{..},"priority":"high","name":"x","wait_ms":10000}
//        -> {"pid":..,"exit":..,"log":"<the captured output>"}
//   {"op":"terminate_all","count":N,"program":..,"args":[..]}  -> {"exits":[...],"seconds":..}
//   {"op":"job","program":..,"args":[..]}  prints {"pid":..} then waits forever (the test ends this process: the child must go too)
//   {"op":"cmdline","args":[..]}            -> {"cmdline":..}
#include <windows.h>

#include <chrono>
#include <iostream>
#include <iterator>
#include <string>

#include "json.hpp"
#include "process.hpp"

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
std::string to_hex(const std::string& bytes) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (unsigned char c : bytes) { out += digits[c >> 4]; out += digits[c & 15]; }
    return out;
}
t98::SpawnSpec spec_of(const nlohmann::json& j) {
    t98::SpawnSpec spec;
    spec.name = j.value("name", "child");
    spec.program = wide(j["program"]);
    for (const auto& a : j["args"]) spec.args.push_back(wide(a));
    if (j.contains("cwd")) spec.working_dir = wide(j["cwd"]);
    if (j.contains("env")) for (const auto& item : j["env"].items()) spec.environment.emplace_back(wide(item.key()), wide(item.value()));
    const std::string priority = j.value("priority", "normal");
    spec.priority = priority == "high" ? t98::Priority::High : priority == "above" ? t98::Priority::AboveNormal : t98::Priority::Normal;
    return spec;
}
}  // namespace

int main() {
    SetConsoleOutputCP(CP_UTF8);
    const std::string text((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
    const nlohmann::json request = nlohmann::json::parse(text, nullptr, false);
    if (!request.is_object()) return 2;
    const std::string op = request["op"];
    nlohmann::json out = nlohmann::json::object();
    if (op == "cmdline") {
        std::vector<std::wstring> args;
        for (const auto& a : request["args"]) args.push_back(wide(a));
        out["cmdline"] = narrow(t98::list2cmdline(args));
    } else if (op == "spawn") {
        std::string error;
        auto child = t98::Child::spawn(spec_of(request), &error);
        if (!child) { out["error"] = error; }
        else {
            const auto code = child->wait(request.value("wait_ms", 10000));
            out["pid"] = child->pid();
            out["exit"] = code ? nlohmann::json(*code) : nlohmann::json(nullptr);
            out["log_hex"] = to_hex(child->log_tail(1000));   // bytes as the child wrote them (the code page is the child's)
            out["tail_hex"] = to_hex(child->log_tail(8));
        }
    } else if (op == "terminate_all") {
        std::vector<std::unique_ptr<t98::Child>> children;
        std::vector<t98::Child*> raw;
        for (int i = 0; i < request.value("count", 1); ++i) {
            children.push_back(t98::Child::spawn(spec_of(request), nullptr));
            raw.push_back(children.back().get());
        }
        const auto start = std::chrono::steady_clock::now();
        t98::terminate_all(raw);
        out["seconds"] = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        out["exits"] = nlohmann::json::array();
        for (auto* c : raw) out["exits"].push_back(c->poll() ? nlohmann::json(*c->poll()) : nlohmann::json(nullptr));
    } else if (op == "job") {
        auto child = t98::Child::spawn(spec_of(request), nullptr);
        std::cout << nlohmann::json{{"pid", child->pid()}}.dump() << std::endl;
        Sleep(INFINITE);
    }
    std::cout << out.dump() << std::endl;
    return 0;
}
