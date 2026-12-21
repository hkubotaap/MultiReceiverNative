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
// Adding, editing and deleting permit rules from the call list, and 「まとめて許可に追加」: the C++ twin of app/usage_rule_edit.py (headless).
// The rules file is changed as it is saved, so another tool's change is not lost. Replayed against the Python (tests/test_controller_usage_rules.py).
#pragma once
#include <array>
#include <map>
#include <optional>
#include <string>
#include <vector>

#include "usage_monitor.hpp"

namespace t98 {

using RuleCells = std::array<std::string, 6>;   // csm, uc, key, ch, secret, note

struct RuleResult {
    bool ok = false;
    std::string message;
};

// PermitRule.parse; the error text when the cells are not valid
std::optional<PrRule> parse_rule(const RuleCells& cells, const std::string& registered, std::string& error);
RuleCells rule_cells(const PrRule& rule);                     // PermitRule.cells()
bool same_rule(const PrRule& a, const PrRule& b);              // equality without the registered date
PrRule registered_from(PrRule rule, const PrRule* old);        // dated as a new row (today) or keeping old's date

RuleCells call_rule_cells(const CallRecord& call, const std::string& alias);
RuleCells merge_call_into_cells(const RuleCells& cells, const CallRecord& call);
std::string rule_summary(const PrRule& rule);
std::string rule_delete_text(const PrRule& rule);

// a bulk action: merge into existing rule #index, add a new row, or skip
struct BulkAction {
    enum Kind { Merge, Add, Skip } kind = Add;
    int index = 0;
    std::string text() const { return kind == Merge ? std::to_string(index) : kind == Add ? "add" : "skip"; }
    bool operator==(const BulkAction& o) const { return kind == o.kind && (kind != Merge || index == o.index); }
};

struct BulkProposal {
    RuleCells cells;
    std::vector<CallRecord> calls;
    std::vector<PrRule> existing;
    bool covered() const;
    BulkAction default_action() const;
    RuleCells merged_cells(int index) const;
    std::vector<std::pair<std::string, BulkAction>> actions() const;   // (label, action) in the dialog's order
    std::pair<std::string, std::string> existing_text() const;         // (既存 column text, tooltip)
};

std::vector<BulkProposal> bulk_proposals(const std::vector<CallRecord>& calls, const std::map<std::string, std::string>& aliases,
                                         const std::function<std::vector<PrRule>(const std::string&)>& rules_for);
std::string bulk_intro(const std::vector<BulkProposal>& proposals, int skipped);

struct BulkRow {
    BulkAction action;
    std::array<std::string, 5> edits;   // uc, key, ch, secret, note
};
// the dialog's edits -> [(old, new)]; an error text (as ValueError) when it cannot be done. fields: cell index (1..4) -> checked (default true)
struct BulkOperation { std::optional<PrRule> old_rule; PrRule new_rule; };
bool bulk_operations(const std::vector<BulkProposal>& proposals, const std::vector<BulkRow>& rows, const std::map<int, bool>& fields,
                     std::vector<BulkOperation>& operations, std::string& error);

// Add (old none), replace, or delete (new none) one rule in the rules file
RuleResult change_rule_file(const std::string& path, const std::optional<PrRule>& old_rule, const std::optional<PrRule>& new_rule);
RuleResult apply_bulk_file(const std::string& path, const std::vector<BulkOperation>& operations);
// the status line after a change: which verdicts the re-judged calls moved to
std::string report_text(bool ok, std::string message, const std::vector<int>& changed_verdicts);

}  // namespace t98
