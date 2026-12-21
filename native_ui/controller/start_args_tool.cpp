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
// controller_start_args: stdin StartInput as JSON -> {"ok": true, "args": [...]} | {"ok": false, "unsupported": bool, "error": text}
#include <iostream>
#include <iterator>

#include "start_args.hpp"

using nlohmann::json;
using namespace t98;

static std::vector<std::int64_t> ints(const json& v) { std::vector<std::int64_t> out; if (v.is_array()) for (const auto& x : v) out.push_back(x.get<std::int64_t>()); return out; }

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        StartInput in;
        in.preferences = request.value("preferences", json::object());
        in.profile = request.value("profile", "");
        in.band = request.value("band", "");
        in.custom_bands = request.value("custom_bands", "");
        in.gain = request["gain"].get<double>();
        in.squelch = request["squelch"].get<double>();
        in.auto_gain = request["auto_gain"].get<bool>();
        in.hardware_agc = request["hardware_agc"].get<bool>();
        in.hackrf = request.value("hackrf", json(nullptr));
        in.exclude = ints(request.value("exclude", json::array()));
        in.mute = ints(request.value("mute", json::array()));
        in.solo = ints(request.value("solo", json::array()));
        std::cout << json{{"ok", true}, {"args", build_backend_args(in)}}.dump() << std::endl;
    } catch (const StartError& e) {
        std::cout << json{{"ok", false}, {"unsupported", e.unsupported}, {"error", e.what()}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"unsupported", true}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
