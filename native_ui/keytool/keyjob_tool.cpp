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
// keytool_keyjob: stdin {"data", "app", "path"} -> runs KeyJob on the recording and waits: {"key", "message", "remembered", "error", "seconds"}. tests/test_keytool_keyjob_native.py.
#include <chrono>
#include <iostream>
#include <iterator>
#include <thread>

#include "json.hpp"
#include "key_job.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        KeyJob job(request["data"].get<std::string>(), request["app"].get<std::string>());
        const auto start = std::chrono::steady_clock::now();
        job.start(request["path"].get<std::string>());
        KeyJob::State s;
        for (int i = 0; i < 6000; ++i) { s = job.state(); if (s.finished) break; std::this_thread::sleep_for(std::chrono::milliseconds(10)); }
        std::cout << json{{"ok", true}, {"finished", s.finished}, {"key", s.key ? json(*s.key) : json(nullptr)}, {"message", s.message}, {"remembered", s.remembered}, {"error", s.error},
                          {"seconds", std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count()}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
