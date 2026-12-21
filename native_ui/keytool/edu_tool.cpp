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
// keytool_edu: stdin {"paths": [path], "gaps": [[summary index, expected_frames|null]]} -> {"summaries": [dict|null], "gaps": [[loss|null, gap|null]]}. tests/test_keytool_edu_native.py.
#include <iostream>
#include <iterator>

#include "edu_summary.hpp"
#include "json.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        std::vector<std::optional<EduSummary>> summaries;
        json out = json::array();
        for (const auto& path : request["paths"]) {
            summaries.push_back(parse_summary(path.get<std::string>()));
            out.push_back(summaries.back() ? summaries.back()->to_json() : json(nullptr));
        }
        json gaps = json::array();
        if (request.contains("gaps"))
            for (const auto& g : request["gaps"]) {
                const auto r = gap_values(summaries[g[0].get<std::size_t>()], g[1].is_null() ? std::nullopt : std::optional<long long>(g[1].get<long long>()));
                gaps.push_back({r.first ? json(*r.first) : json(nullptr), r.second ? json(*r.second) : json(nullptr)});
            }
        std::cout << json{{"ok", true}, {"summaries", out}, {"gaps", gaps}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
