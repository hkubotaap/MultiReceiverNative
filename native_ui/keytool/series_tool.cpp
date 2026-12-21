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
// keytool_series: stdin {"dll", "model", "cases": [{"blocks": ["0101…"], "force": bool, "check_key": int|null}]} -> per case the search_all_series list, the SeriesResult and check_recording_key.
// tests/test_keytool_search_native.py compares them with core.secret.onnx_cracker.SecretCracker.
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "series_search.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
std::wstring wide(const std::string& s) { return std::wstring(s.begin(), s.end()); }
json result_json(const SeriesResult& r) {
    json out = {{"key", r.key ? json(*r.key) : json(nullptr)}, {"accepted", r.accepted}, {"verification", r.verification}, {"evidence", r.evidence ? json(*r.evidence) : json(nullptr)}};
    json candidates = json::array();
    for (const auto& c : r.candidates) candidates.push_back({{"key", c.key}, {"score", c.score}, {"match", c.match}, {"positive_blocks", c.positive_blocks}});
    out["candidates"] = candidates;
    if (r.linear) {
        json linear = {{"key", r.linear->code ? json(*r.linear->code) : json(nullptr)}, {"series", r.linear->series ? json(*r.linear->series) : json(nullptr)}, {"candidate", r.linear->candidate ? json(*r.linear->candidate) : json(nullptr)},
                       {"candidate_series", r.linear->candidate_series ? json(*r.linear->candidate_series) : json(nullptr)}, {"score", r.linear->score}, {"margin", r.linear->margin}};
        json list = json::array();
        for (const auto& c : r.linear->candidates) list.push_back({c.series, c.code, c.score});
        linear["candidates"] = list;
        out["linear"] = linear;
    } else out["linear"] = nullptr;
    return out;
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        SeriesSearch search(std::make_shared<t98::secret::HybridModel>(wide(request["dll"].get<std::string>()), wide(request["model"].get<std::string>()), 2));
        json results = json::array();
        for (const auto& c : request["cases"]) {
            std::vector<std::string> blocks;
            for (const auto& b : c["blocks"]) { std::string bits; for (char ch : b.get<std::string>()) bits.push_back(ch == '1' ? 1 : 0); blocks.push_back(std::move(bits)); }
            SeriesResult last;
            const auto list = search.search_all_series(blocks, c.value("force", false), last);
            json row = {{"list", json::array()}, {"result", result_json(last)}};
            for (const auto& e : list) row["list"].push_back({e.key, e.match, e.score});
            if (c.contains("check_key") && !c["check_key"].is_null()) row["check"] = result_json(search.check_recording_key(blocks, c["check_key"].get<std::uint32_t>()));
            results.push_back(row);
        }
        std::cout << json{{"ok", true}, {"results", results}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
