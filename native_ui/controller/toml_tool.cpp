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
// controller_toml: reads a TOML document on stdin, prints it as JSON ({"ok": true, "value": ...} or {"ok": false, "error": ...})
#include <cmath>
#include <iostream>
#include <iterator>
#include <string>

#include "toml.hpp"

// JSON cannot carry inf / nan: they travel as {"__float__": "inf" | "-inf" | "nan"}
static void encode_non_finite(nlohmann::json& v) {
    if (v.is_number_float() && !std::isfinite(v.get<double>())) {
        const double d = v.get<double>();
        v = nlohmann::json{{"__float__", std::isnan(d) ? "nan" : d < 0 ? "-inf" : "inf"}};
    } else if (v.is_array() || v.is_object()) {
        for (auto& item : v) encode_non_finite(item);
    }
}

int main() {
    const std::string text((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
    nlohmann::json value;
    std::string error;
    if (t98::parse_toml(text, value, &error)) { encode_non_finite(value); std::cout << nlohmann::json{{"ok", true}, {"value", value}}.dump() << std::endl; }
    else std::cout << nlohmann::json{{"ok", false}, {"error", error}}.dump() << std::endl;
    return 0;
}
