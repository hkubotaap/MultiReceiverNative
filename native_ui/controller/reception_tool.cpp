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
// controller_reception: stdin {"profile": path or "", "band": key or "", "frequencies": [Hz or null...]} -> the resolved reception
// of each frequency on the band, or {"ok": false}.
#include <fstream>
#include <iostream>
#include <iterator>

#include "reception_plan.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

using nlohmann::json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string profile = request.value("profile", ""), band_key = request.value("band", "");
        const auto bands = load_bands("");
        json plan = parse_reception(nullptr);
        if (!profile.empty()) {
            std::ifstream in(P(profile), std::ios::binary);
            if (!in) throw std::runtime_error("cannot open the profile");
            json document;
            std::string error;
            if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error)) throw std::runtime_error(error);
            plan = parse_reception(document.contains("reception") ? document["reception"] : json(nullptr));
        }
        const Band* band = band_key.empty() ? nullptr : find_band(bands, band_key);
        json rows = json::array();
        for (const auto& f : request["frequencies"])
            rows.push_back(resolve_reception(plan, band, f.is_null() ? std::nullopt : std::optional<double>(f.get<double>()), bands).to_json());
        std::cout << json{{"ok", true}, {"rows", rows}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
