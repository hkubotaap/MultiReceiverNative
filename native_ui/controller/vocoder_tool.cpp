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
#include <iostream>
#include "vocoder_probe.hpp"
int main() {
    try {
        nlohmann::ordered_json request; std::cin >> request;
        std::cout << nlohmann::ordered_json{{"catalog", t98::native_vocoder_catalog(request.at("app").get<std::string>(),request.value("recording",false))}, {"error", nullptr}}.dump(-1, ' ', false, nlohmann::ordered_json::error_handler_t::replace) << std::endl;
        return 0;
    } catch (const std::exception& e) { std::cout << nlohmann::ordered_json{{"error", e.what()}}.dump() << std::endl; return 1; }
}
