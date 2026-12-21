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
// controller_control: reads a JSON list of controls on stdin, prints a JSON list: each control's packet as hex, or null.
#include <iostream>
#include <iterator>
#include <string>

#include "control_packets.hpp"

int main() {
    const std::string text((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
    const nlohmann::json controls = nlohmann::json::parse(text, nullptr, false);
    if (!controls.is_array()) return 2;
    nlohmann::json out = nlohmann::json::array();
    for (const auto& control : controls) {
        const auto packet = t98::encode_control(control);
        if (!packet) { out.push_back(nullptr); continue; }
        static const char* digits = "0123456789abcdef";
        std::string hex;
        for (unsigned char c : *packet) { hex += digits[c >> 4]; hex += digits[c & 15]; }
        out.push_back(hex);
    }
    std::cout << out.dump() << "\n";
    return 0;
}
