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
// controller_housekeeping: stdin {"op": "trim"|"pending"|"temp", ...} -> the result. tests/test_controller_housekeeping.py compares it with core.pipeline.housekeeping.
//   trim:    {"path", "max_bytes", "keep_bytes"} -> {"trimmed"}
//   pending: {"data_dir", "now", "max_age"}      -> {"count", "recycled": [paths]} (the recycle bin is replaced by a list)
//   temp:    {"dir", "now"}                       -> {"removed", "trimmed"}
#include <iostream>
#include <iterator>

#include "housekeeping.hpp"
#include "json.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string op = request["op"];
        json out = {{"ok", true}};
        if (op == "trim") out["trimmed"] = housekeeping::trim_log(request["path"], request["max_bytes"], request["keep_bytes"]);
        else if (op == "pending") {
            json recycled = json::array();
            out["count"] = housekeeping::clean_pending(request["data_dir"], request["now"], request["max_age"], [&](const std::vector<std::string>& paths) { for (const auto& p : paths) recycled.push_back(p); return true; });
            out["recycled"] = recycled;
        } else if (op == "temp") {
            const auto result = housekeeping::clean_temp(request["dir"], request["now"]);
            out["removed"] = result.first; out["trimmed"] = result.second;
        }
        std::cout << out.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
