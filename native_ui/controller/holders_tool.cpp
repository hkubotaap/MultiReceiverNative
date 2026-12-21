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
// controller_holders: stdin {"processes": [{pid, ppid, name, cmdline, created}], "own_pid"} -> the holders; or {"live": true} -> the live table's own entry
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "sdr_holders.hpp"

using nlohmann::json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        if (request.value("live", false)) {
            const auto all = list_processes();
            json rows = json::array();
            for (const auto& p : all) rows.push_back({{"pid", p.pid}, {"ppid", p.ppid}, {"name", p.name}, {"cmdline", p.cmdline}, {"created", p.created}});
            std::cout << json{{"ok", true}, {"processes", rows}}.dump() << std::endl;
            return 0;
        }
        std::vector<Proc> processes;
        for (const auto& p : request["processes"]) processes.push_back({p["pid"], p["ppid"], p["name"], p["cmdline"], p["created"]});
        json out = json::array();
        const auto found = request.value("native", false) ? find_native_instances(processes, request["own_pid"]) : find_holders(processes, request["own_pid"]);
        for (const auto& h : found) {
            json members = json::array();
            for (const auto& m : h.members) members.push_back(m.pid);
            out.push_back({{"root", h.root.pid}, {"members", members}, {"label", h.label}, {"detail", h.detail}, {"external", h.external}});
        }
        std::cout << json{{"ok", true}, {"holders", out}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
