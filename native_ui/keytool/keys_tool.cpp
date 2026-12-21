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
// keytool_keys: stdin {"cache": path, "queries": [{"recording", "frequency", "uc", "stamp": [size, mtime]|null, "context": {...}|null, "metadata": path}]} -> {"keys": [int], "identities": [text]}.
// tests/test_keytool_keys_native.py compares it with core.secret.recording_keys.RecordingKeyCache.
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "key_cache.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        RecordingKeyCache cache(request["cache"].get<std::string>());
        json keys = json::array(), identities = json::array();
        for (const auto& q : request["queries"]) {
            auto opt = [&](const char* name) { return q[name].is_null() ? std::optional<long long>() : std::optional<long long>(q[name].get<long long>()); };
            std::optional<Stamp> stamp;
            if (!q["stamp"].is_null()) stamp = Stamp{q["stamp"][0].get<long long>(), q["stamp"][1].get<long long>()};
            std::optional<json> context;
            if (!q["context"].is_null()) context = q["context"];
            keys.push_back(cache.lookup(q["recording"], opt("frequency"), opt("uc"), stamp, context, q.value("metadata", std::string())));
            identities.push_back(cache.identity(q["recording"]));
        }
        std::cout << json{{"ok", true}, {"keys", keys}, {"identities", identities}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
