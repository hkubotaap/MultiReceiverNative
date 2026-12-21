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
// keytool_csm: stdin {"edu": path, "aliases": {csm: name}} -> {"segments": [[csm, start, end]], "suspects": [frame], "describe", "describe_suspected"}.
// tests/test_keytool_csm_native.py compares it with core.analysis.call_csm.
#include <iostream>
#include <iterator>

#include "call_csm.hpp"
#include "json.hpp"
#include "offline_render.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const auto rows = load_edu_rows(request["edu"].get<std::string>());
        if (!rows) { std::cout << json{{"ok", false}, {"error", "cannot open"}}.dump() << std::endl; return 0; }
        std::map<std::string, std::string> aliases;
        for (const auto& [k, v] : request["aliases"].items()) aliases[k] = v.get<std::string>();
        const auto segments = csm_segments(*rows);
        const auto suspects = suspected_switches(*rows, segments);
        json list = json::array();
        for (const auto& s : segments) list.push_back({s.csm, s.start, s.end});
        std::cout << json{{"ok", true}, {"segments", list}, {"suspects", suspects}, {"describe", describe_csm(segments, aliases)}, {"describe_suspected", describe_suspected(suspects)}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
