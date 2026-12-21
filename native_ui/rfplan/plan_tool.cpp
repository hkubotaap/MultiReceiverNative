/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// rfplan_plan: with no arguments, stdin {"args": [...], "distribution_root", "custom_bands", "program_exists"} -> {"kind": "plan"|"not_used"|"error", "plan"|"message"}
// (tests/test_rfplan_plan.py). With arguments, the planner as the supervisor runs it: rfplan_plan.exe <the backend's arguments> --write-plan PATH
// (exit 0 with the plan written, 3 when rf_backend.exe does not cover the receiver, 1 for an error with the reason on stderr).
#include <windows.h>

#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "rf_plan.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {
std::string narrow(const std::wstring& text) {
    if (text.empty()) return "";
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), out.data(), size, nullptr, nullptr);
    return out;
}
}  // namespace

int wmain(int argc, wchar_t** argv) {
    try {
        rfplan::PlanEnvironment environment;
        if (argc <= 1) {
            const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
            environment.distribution_root = request.value("distribution_root", std::string());
            environment.custom_bands = request.value("custom_bands", std::string());
            environment.program_exists = request.value("program_exists", true);
            if (request.contains("remote_metadata")) {   // tests: the server's answer without a server
                const std::string answer = request["remote_metadata"].is_string() ? request["remote_metadata"].get<std::string>() : std::string();
                environment.remote_metadata = [answer](const std::string&, int, std::string& metadata, std::string& error) {
                    if (answer.empty()) { error = "cannot connect to the RF server"; return false; }
                    metadata = answer;
                    return true;
                };
            }
            const auto result = rfplan::build_plan(request["args"].get<std::vector<std::string>>(), environment);
            json out = {{"ok", true}, {"kind", result.kind == rfplan::PlanResult::Kind::Plan ? "plan" : result.kind == rfplan::PlanResult::Kind::NotUsed ? "not_used" : "error"}};
            if (result.kind == rfplan::PlanResult::Kind::Plan) out["plan"] = result.plan; else out["message"] = result.message;
            std::cout << out.dump() << std::endl;
            return 0;
        }
        wchar_t path[MAX_PATH * 4];
        GetModuleFileNameW(nullptr, path, static_cast<DWORD>(sizeof path / sizeof path[0]));
        const std::filesystem::path root = std::filesystem::path(path).parent_path().parent_path().parent_path();   // native_ui\bin\x.exe -> the distribution
        environment.distribution_root = narrow(root.wstring());
        environment.custom_bands = narrow((root / L"data" / L"custom_bands.json").wstring());
        environment.program_exists = std::filesystem::exists(root / L"app" / L"core" / L"rf" / L"chanbank" / L"rf_backend.exe");
        std::vector<std::string> args;
        std::string plan_path;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = narrow(argv[i]);
            if (arg == "--write-plan" && i + 1 < argc) { plan_path = narrow(argv[i + 1]); args.push_back(arg); args.push_back(plan_path); ++i; }
            else args.push_back(arg);
        }
        const auto result = rfplan::build_plan(args, environment);
        if (result.kind == rfplan::PlanResult::Kind::NotUsed) { std::cout << "RF program does not support this configuration: " << result.message << std::endl; return 3; }
        if (result.kind == rfplan::PlanResult::Kind::Error) { std::cerr << result.message << std::endl; return 1; }
        if (plan_path.empty()) { std::cerr << "--write-plan PATH is required" << std::endl; return 2; }
        std::ofstream out(P(plan_path), std::ios::binary | std::ios::trunc);
        out << result.plan.dump();
        return out ? 0 : 1;
    } catch (const std::exception& e) { std::cerr << e.what() << std::endl; return 1; }
}
