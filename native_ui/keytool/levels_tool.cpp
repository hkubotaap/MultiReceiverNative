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
// keytool_levels: stdin {"data": dir, "names": [path]} -> {"keys": [[start, hz]|null], "levels": [db|null]}. tests/test_keytool_levels_native.py.
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "reception_levels.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        ReceptionLevels levels(request["data"].get<std::string>());
        json keys = json::array(), values = json::array();
        for (const auto& name : request["names"]) {
            const auto key = recording_key(name.get<std::string>());
            keys.push_back(key ? json::array({key->first, key->second}) : json(nullptr));
            const auto db = levels.level_db(name.get<std::string>());
            values.push_back(db ? json(*db) : json(nullptr));
        }
        std::cout << json{{"ok", true}, {"keys", keys}, {"levels", values}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
