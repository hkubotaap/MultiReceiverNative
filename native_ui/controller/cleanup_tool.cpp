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
// controller_cleanup: stdin {"data_dir", "dqpsk_dir", "now", "today", "policy": {keep_days, cap_gb, cap_kinds}, "selection": [[kind, day]...]} -> {days, usage, plan, preview, lines, total, clean}.
// tests/test_controller_cleanup.py compares it with core.audio.data_cleanup and app.data_cleanup_service.
#include <filesystem>
#include <iostream>
#include <iterator>

#include "data_cleanup.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98;
namespace dc = t98::cleanup;

int main() {
    try {
        const nlohmann::json request = nlohmann::json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const dc::Layout layout(request["data_dir"].get<std::string>(), request.value("dqpsk_dir", std::string()));
        const dc::Inventory inventory(layout);
        json out = json::object();
        out["days"] = inventory.days();
        json usage = json::object();
        for (const auto& day : inventory.days()) for (const auto& kind : dc::kKinds) { const auto u = inventory.usage(kind, day); usage[kind + "|" + day] = json::array({u.count, u.bytes}); }
        out["usage"] = usage;
        dc::Policy policy;
        for (const auto& [kind, days] : request["policy"]["keep_days"].items()) policy.keep_days[kind] = days.get<long long>();
        policy.cap_bytes = static_cast<long long>(request["policy"]["cap_gb"].get<double>() * static_cast<double>(1LL << 30));
        policy.cap_kinds = request["policy"]["cap_kinds"].get<std::vector<std::string>>();
        const auto plan = dc::plan_auto(inventory, policy, request["today"].get<std::string>());
        out["plan"] = plan;
        out["preview"] = dc::plan_preview(inventory, policy, plan);
        out["lines"] = dc::plan_lines(inventory, plan);
        out["total"] = dc::total_text(inventory);
        if (request.contains("selection")) {
            dc::Selection selection;
            for (const auto& item : request["selection"]) selection.emplace_back(item[0].get<std::string>(), item[1].get<std::string>());
            const auto result = dc::clean(layout, selection, [](const std::vector<std::string>& paths) {
                std::error_code ec;
                for (const auto& p : paths) std::filesystem::remove_all(P(p), ec);
                return 0;
            }, request["now"].get<double>());
            json moved = json::array();
            for (const auto& p : result.moved) moved.push_back(p);
            out["clean"] = {{"moved", moved}, {"errors", result.errors.size()}, {"skipped", result.skipped}, {"files", result.files}, {"bytes", result.bytes}, {"summary", dc::summary_text(result)}};
        }
        std::cout << json{{"ok", true}, {"result", out}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
