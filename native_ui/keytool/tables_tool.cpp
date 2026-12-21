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
// keytool_tables: stdin {"data": dir, "steps": [{"op": ..., ...}]} -> {"results": [...]}. ops: load_config, save_config{config}, load_csm, save_csm{map}, load_user, save_user{map},
// load_maker, save_maker{map}, bindings, manual_full, set_binding{kind, value, key}. tests/test_keytool_tables_native.py compares each with key_tool.py.
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "tables.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
json number_map(const NumberAlias& m) { json o = json::array(); for (const auto& [k, v] : m) o.push_back({k, v}); return o; }
NumberAlias number_in(const json& j) { NumberAlias m; for (const auto& e : j) m[e[0].get<long long>()] = e[1].get<std::string>(); return m; }
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string data = request["data"];
        json results = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"];
            json r = nullptr;
            if (op == "load_config") r = load_config(data);
            else if (op == "save_config") save_config(data, step["config"]);
            else if (op == "load_csm") { r = json::array(); for (const auto& [k, v] : load_csm_alias(data)) r.push_back({k, v}); }
            else if (op == "save_csm") { CsmAlias m; for (const auto& e : step["map"]) m[e[0].get<std::string>()] = e[1].get<std::string>(); save_csm_alias(data, m); }
            else if (op == "load_user") r = number_map(load_user_alias(data));
            else if (op == "save_user") save_user_alias(data, number_in(step["map"]));
            else if (op == "load_maker") r = number_map(load_maker_codes(data));
            else if (op == "save_maker") save_maker_codes(data, number_in(step["map"]));
            else if (op == "bindings") { r = json::array(); for (const auto& b : load_key_bindings(data)) r.push_back({b.kind, b.kind == "csm" ? json(b.csm) : json(b.number), b.key}); }
            else if (op == "manual_full") {
                const ManualKeys k = load_manual_keys_full(data);
                json csm = json::array(), freq = json::array(), user = json::array();
                for (const auto& [a, b] : k.by_csm) csm.push_back({a, b});
                for (const auto& [a, b] : k.by_freq) freq.push_back({a, b});
                for (const auto& [a, b] : k.by_user) user.push_back({a, b});
                r = json::array({csm, freq, user});
            }
            else if (op == "set_binding") set_key_binding(data, step["kind"], step["value"].get<std::string>(), step["key"].get<long long>());
            results.push_back(r);
        }
        std::cout << json{{"ok", true}, {"results", results}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
