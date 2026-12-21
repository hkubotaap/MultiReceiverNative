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
// controller_usage_rules: stdin {ops: [...]} -> {ok, results: [...]}. Each op is one of the functions of app/usage_rule_edit.py:
//   call_cells {call, alias}, merge {cells, call}, delete_text/summary {cells}, report {ok, message, verdicts},
//   change {path, old: cells|null, new: cells|null}, bulk {path, calls, aliases, rows: [{action, edits}], fields: {i: bool}, apply}
// tests/test_controller_usage_rules.py compares it with the Python.
#include <iostream>
#include <iterator>

#include "usage_rules.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {

CallRecord call_from(const nlohmann::json& v) {
    CallRecord c;
    c.channel_id = v.value("channel_id", 0);
    c.channel_label = v["label"].get<std::string>();
    if (!v["csm"].is_null()) c.csm = v["csm"].get<std::string>();
    if (!v["user_code"].is_null()) c.user_code = v["user_code"].get<std::int64_t>();
    if (!v["encrypted"].is_null()) c.encrypted = v["encrypted"].get<bool>();
    if (!v["key"].is_null()) c.key = v["key"].get<std::int64_t>();
    c.key_estimated = v.value("key_estimated", false);
    c.data = v.value("data", false);
    c.ended = true;
    for (const auto& k : v["channel_keys"]) {
        PrChannel ch;
        std::memset(&ch, 0, sizeof ch);
        if (k.is_number_integer()) { ch.is_hz = 1; ch.hz = k.get<std::int64_t>(); }
        else std::snprintf(ch.text, sizeof ch.text, "%s", k.get<std::string>().c_str());
        c.channel_keys.push_back(ch);
    }
    return c;
}

RuleCells cells_from(const nlohmann::json& v) {
    RuleCells c;
    for (std::size_t i = 0; i < 6; ++i) c[i] = v[i].get<std::string>();
    return c;
}

json cells_json(const RuleCells& c) { return json(std::vector<std::string>(c.begin(), c.end())); }

std::optional<PrRule> rule_from(const nlohmann::json& v, std::string& error) {
    if (v.is_null()) return std::nullopt;
    return parse_rule(cells_from(v), v.size() > 6 ? v[6].get<std::string>() : std::string(), error);
}

}  // namespace

int main() {
    try {
        const nlohmann::json request = nlohmann::json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        json results = json::array();
        for (const auto& op : request["ops"]) {
            const std::string name = op["op"].get<std::string>();
            json out = {{"op", name}};
            std::string error;
            if (name == "call_cells") out["cells"] = cells_json(call_rule_cells(call_from(op["call"]), op["alias"].get<std::string>()));
            else if (name == "merge") out["cells"] = cells_json(merge_call_into_cells(cells_from(op["cells"]), call_from(op["call"])));
            else if (name == "summary") { const auto r = rule_from(op["cells"], error); out["text"] = rule_summary(*r); out["delete"] = rule_delete_text(*r); }
            else if (name == "report") {
                out["text"] = report_text(op["ok"].get<bool>(), op["message"].get<std::string>(), op["verdicts"].get<std::vector<int>>());
            } else if (name == "change") {
                const auto old_rule = rule_from(op["old"], error);
                const auto new_rule = rule_from(op["new"], error);
                const auto r = change_rule_file(op["path"].get<std::string>(), old_rule, new_rule);
                out["ok"] = r.ok;
                out["message"] = r.message;
            } else if (name == "bulk") {
                std::vector<CallRecord> calls;
                for (const auto& c : op["calls"]) calls.push_back(call_from(c));
                std::map<std::string, std::string> aliases;
                for (const auto& [k, v] : op["aliases"].items()) aliases[k] = v.get<std::string>();
                std::vector<std::string> errors;
                const auto rules = load_rules(op["path"].get<std::string>(), &errors);
                const auto proposals = bulk_proposals(calls, aliases, [&](const std::string& csm) {
                    std::vector<PrRule> mine;
                    for (const auto& r : rules) if (csm == r.csm) mine.push_back(r);
                    return mine;
                });
                json shown = json::array();
                for (const auto& p : proposals) {
                    json actions = json::array(), merged = json::object();
                    for (const auto& [label, action] : p.actions()) {
                        actions.push_back({label, action.text()});
                        merged[action.text()] = cells_json(action.kind == BulkAction::Merge ? p.merged_cells(action.index) : p.cells);
                    }
                    const auto existing = p.existing_text();
                    shown.push_back({{"cells", cells_json(p.cells)}, {"existing", existing.first}, {"tip", existing.second}, {"actions", actions},
                                     {"default", p.default_action().text()}, {"merged", merged}, {"calls", p.calls.size()}});
                }
                out["proposals"] = shown;
                out["intro"] = bulk_intro(proposals, op.value("skipped", 0));
                if (op.contains("rows")) {
                    std::vector<BulkRow> rows;
                    for (std::size_t i = 0; i < op["rows"].size(); ++i) {
                        const auto& row = op["rows"][i];
                        BulkRow r;
                        const std::string action = row["action"].get<std::string>();
                        const auto choices = proposals[i].actions();
                        for (const auto& [label, a] : choices) if (a.text() == action) r.action = a;
                        for (std::size_t k = 0; k < 5; ++k) r.edits[k] = row["edits"][k].get<std::string>();
                        rows.push_back(r);
                    }
                    std::map<int, bool> fields;
                    for (const auto& [k, v] : op["fields"].items()) fields[std::stoi(k)] = v.get<bool>();
                    std::vector<BulkOperation> operations;
                    std::string message;
                    if (!bulk_operations(proposals, rows, fields, operations, message)) { out["ok"] = false; out["message"] = message; }
                    else {
                        const auto r = apply_bulk_file(op["path"].get<std::string>(), operations);
                        out["ok"] = r.ok;
                        out["message"] = r.message;
                    }
                }
            }
            results.push_back(out);
        }
        std::cout << json{{"ok", true}, {"results", results}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
