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
// keytool_filters: stdin {"pure": {...}} for the pure functions, or {"data", "bands", "alias", "paths", "fields", "filters": [saved dicts]} for the field values and the filters.
// tests/test_keytool_filters_native.py compares them with key_tool.py.
#include <iostream>
#include <iterator>

#include "filters.hpp"
#include "json.hpp"
#include "reception_levels.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
json optional_json(const std::optional<std::string>& v) { return v ? json(*v) : json(nullptr); }
}

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        json out = json::object();
        if (request.contains("pure")) {
            const json& p = request["pure"];
            json rows = json::array();
            for (const auto& t : p["tod"]) { const auto v = parse_time_of_day(t.get<std::string>()); rows.push_back(v ? json(*v) : json(nullptr)); }
            out["tod"] = rows;
            rows = json::array();
            for (const auto& q : p["in_tod"]) rows.push_back(in_time_of_day(q[0].get<std::string>(), {q[1].get<std::string>(), q[2].get<std::string>()}));
            out["in_tod"] = rows;
            rows = json::array();
            for (const auto& q : p["dt"]) rows.push_back(optional_json(parse_dt_key(q[0].get<std::string>(), q[1].get<bool>())));
            out["dt"] = rows;
            rows = json::array();
            for (const auto& q : p["fmt"]) rows.push_back(fmt_dt_key(q.get<std::string>()));
            out["fmt"] = rows;
            rows = json::array();
            for (const auto& q : p["level"]) {
                const auto level = parse_level_filter(q);
                rows.push_back(level ? json::array({level->lo ? json(*level->lo) : json(nullptr), level->hi ? json(*level->hi) : json(nullptr), level->unknown, level_filter_text(*level)}) : json(nullptr));
            }
            out["level"] = rows;
            rows = json::array();
            for (const auto& q : p["deserialize"]) {
                const Filters f = deserialize_filters(q);
                json fields = json::array();
                for (const auto& x : f.fields) { json values = json::array(); for (const auto& v : x.values) values.push_back(v.to_json()); fields.push_back({x.field, x.mode, values}); }
                rows.push_back({fields, f.duration ? json::array({f.duration->first, f.duration->second}) : json(nullptr)});
            }
            out["deserialize"] = rows;
        }
        if (request.contains("texts")) {
            const json& t = request["texts"];
            ValueTexts texts;
            for (const auto& e : t["user_alias"]) texts.user_alias[e[0].get<long long>()] = e[1].get<std::string>();
            for (const auto& e : t["makers"]) texts.makers[e[0].get<long long>()] = e[1].get<std::string>();
            json values = json::array();
            for (const auto& q : t["values"]) { const auto v = Value::from_json(q[1]); values.push_back(v ? fval_text(q[0].get<std::string>(), *v, texts) : std::string()); }
            out["fval"] = values;
            json chips = json::array();
            for (const auto& saved : t["filters"]) {
                Filters filters = deserialize_filters(saved);
                if (saved.contains("time")) filters.time = std::make_pair(saved["time"][0].get<std::string>(), saved["time"][1].get<std::string>());
                if (saved.contains("tod")) filters.tod = std::make_pair(saved["tod"][0].get<std::string>(), saved["tod"][1].get<std::string>());
                if (saved.contains("level")) filters.level = parse_level_filter(saved["level"]);
                json row = json::array();
                for (const auto& c : filter_conditions(filters, texts, saved.value("hide_low", false), saved.value("crc_min", 60), saved.value("crc_max", 100), saved.value("keep_unknown", true))) row.push_back({c.first, c.second});
                chips.push_back(row);
            }
            out["chips"] = chips;
        }
        if (request.contains("paths")) {
            const Layout layout = layout_for(request["data"].get<std::string>());
            CsmAlias alias;
            for (const auto& e : request["alias"]) alias[e[0].get<std::string>()] = e[1].get<std::string>();
            ReceptionLevels levels(request["data"].get<std::string>());
            RecordingFields fields(layout, alias, load_manual_keys_full(request["data"].get<std::string>()), request.value("bands", std::string()), [&](const std::string& p) { return levels.level_db(p); });
            json values = json::array();
            for (const auto& path : request["paths"]) {
                json row = json::array();
                for (const auto& name : request["fields"]) row.push_back(fields.field(path.get<std::string>(), name.get<std::string>()).to_json());
                values.push_back(row);
            }
            out["fields"] = values;
            json passed = json::array();
            for (const auto& saved : request["filters"]) {
                Filters filters = deserialize_filters(saved);
                if (saved.contains("time")) filters.time = std::make_pair(saved["time"][0].get<std::string>(), saved["time"][1].get<std::string>());
                if (saved.contains("tod")) filters.tod = std::make_pair(saved["tod"][0].get<std::string>(), saved["tod"][1].get<std::string>());
                if (saved.contains("level")) filters.level = parse_level_filter(saved["level"]);
                json row = json::array();
                for (const auto& path : request["paths"]) row.push_back(passes_filters(path.get<std::string>(), filters, fields));
                passed.push_back(row);
            }
            out["passed"] = passed;
        }
        std::cout << json{{"ok", true}, {"result", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
