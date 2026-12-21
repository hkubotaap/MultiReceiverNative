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
// keytool_rows: stdin {"data", "alias": [[csm, alias]], "user_alias": [[uc, alias]], "paths": [path], "columns": [name]} -> per path the recording_row, the details and the sort keys, and for
// each column the order of all paths both ways. tests/test_keytool_rows_native.py.
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "list_rows.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string data = request["data"];
        CsmAlias alias;
        for (const auto& e : request["alias"]) alias[e[0].get<std::string>()] = e[1].get<std::string>();
        NumberAlias user_alias;
        for (const auto& e : request["user_alias"]) user_alias[e[0].get<long long>()] = e[1].get<std::string>();
        ReceptionLevels levels(data);
        RecordingFields fields(layout_for(data), alias, load_manual_keys_full(data), "", [&](const std::string& p) { return levels.level_db(p); });
        RowModel model(fields, levels, alias, user_alias);
        std::vector<std::string> paths;
        for (const auto& p : request["paths"]) paths.push_back(p.get<std::string>());
        json rows = json::array();
        for (const auto& path : paths) {
            const auto d = model.details(path);
            json details = {{"color", d.color}, {"csm", d.csm}, {"uc", d.uc}, {"secret", d.secret}, {"crc", d.crc}, {"loss", d.loss}, {"gap", d.gap}, {"level", d.level}};
            if (d.ch) details["ch"] = *d.ch;
            if (d.freq) details["freq"] = *d.freq;
            json keys = json::object();
            for (const auto& c : request["columns"]) keys[c.get<std::string>()] = model.sort_value(path, c.get<std::string>()).to_json();
            rows.push_back({{"row", recording_row(path, fields.duration(path), fields)}, {"details", details}, {"keys", keys}});
        }
        json orders = json::object();
        for (const auto& c : request["columns"])
            for (const bool desc : {false, true}) orders[c.get<std::string>() + (desc ? ":desc" : ":asc")] = model.sort_files(paths, c.get<std::string>(), desc);
        json labels = json::array();
        for (const auto& f : request["frequencies"]) labels.push_back({channel_label(f.get<long long>()), frequency_label(f.get<long long>(), fields), user_label(f.get<long long>(), user_alias)});
        std::cout << json{{"ok", true}, {"rows", rows}, {"orders", orders}, {"labels", labels}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
