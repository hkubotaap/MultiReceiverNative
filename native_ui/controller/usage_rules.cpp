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
#include "usage_rules.hpp"

#include <algorithm>
#include <cstring>
#include <ctime>
#include <functional>
#include <set>

extern "C" {
#include "key_store.h"
}

namespace t98 {
namespace {

std::string key_text(std::int64_t key) {
    char out[16];
    t98_key_format(key, out);
    return out;
}

std::string without_ch(std::string label) {   // channel_label.replace(" CH", "")
    for (auto at = label.find(" CH"); at != std::string::npos; at = label.find(" CH")) label.erase(at, 3);
    return label;
}

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    if (b == std::string::npos) return {};
    return s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

std::string replace_all(std::string s, const std::string& from, const std::string& to) {
    for (std::size_t at = s.find(from); at != std::string::npos; at = s.find(from, at + to.size())) s.replace(at, from.size(), to);
    return s;
}

std::vector<std::string> comma_tokens(const std::string& text) {   // str(text).replace("、", ",").split(",") stripped, non-empty
    std::vector<std::string> out;
    const std::string t = replace_all(text, "、", ",");
    std::size_t start = 0;
    while (true) {
        const auto comma = t.find(',', start);
        const std::string token = strip(t.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
        if (!token.empty()) out.push_back(token);
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return out;
}

bool all_digits(const std::string& s) {
    return !s.empty() && std::all_of(s.begin(), s.end(), [](unsigned char c) { return c >= '0' && c <= '9'; });
}

// the three normalisers of merge_call_into_cells: a comparable text for a value
enum class Normalise { UserCode, Key, Channel };
std::string normalised(const std::string& text, Normalise kind) {
    if (kind == Normalise::UserCode) return all_digits(text) ? "i" + std::to_string(std::stoll(text)) : "s" + text;
    if (kind == Normalise::Key) {
        std::int32_t key = 0;
        if (t98_key_parse(text.data(), text.size(), 0, &key) == T98_KEY_OK) return "k" + std::to_string(key);
        return "s" + text;
    }
    PrChannel channel;
    if (!pr_channel_key(text.c_str(), &channel)) return "none";
    return channel.is_hz ? "h" + std::to_string(channel.hz) : "n" + std::string(channel.text);
}

std::string add_value(const std::string& text, const std::optional<std::string>& value, Normalise kind) {
    const auto values = comma_tokens(text);
    if (values.empty() || !value) return text;
    const std::string wanted = normalised(*value, kind);
    for (const auto& v : values) if (normalised(v, kind) == wanted) return text;
    std::string out;
    for (const auto& v : values) out += v + ",";
    return out + *value;
}

std::string today() {
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char buffer[16];
    std::strftime(buffer, sizeof buffer, "%Y-%m-%d", &local);
    return buffer;
}

std::string load_error_text(const std::vector<std::string>& errors) {
    std::string out;
    for (std::size_t i = 0; i < errors.size(); ++i) out += (i ? " / " : "") + errors[i];
    return "許可リストに読み込めない行があるため変更しません: " + out;
}

std::ptrdiff_t find_rule(const std::vector<PrRule>& rules, const PrRule& wanted) {
    for (std::size_t i = 0; i < rules.size(); ++i) if (same_rule(rules[i], wanted)) return static_cast<std::ptrdiff_t>(i);
    return -1;
}

bool save(const std::string& path, const std::vector<PrRule>& rules) { return pr_save(path.c_str(), rules.data(), static_cast<int>(rules.size())) == 0; }

}  // namespace

std::optional<PrRule> parse_rule(const RuleCells& cells, const std::string& registered, std::string& error) {
    PrRule rule;
    char message[512];
    if (pr_parse(cells[0].c_str(), cells[1].c_str(), cells[2].c_str(), cells[3].c_str(), cells[4].c_str(), cells[5].c_str(), registered.c_str(), &rule,
                 message, sizeof message) != 0) {
        error = message;
        return std::nullopt;
    }
    return rule;
}

RuleCells rule_cells(const PrRule& rule) {
    char buffer[PR_TEXT * 7];
    RuleCells cells;
    const int length = pr_cells(&rule, buffer, sizeof buffer);
    int at = 0;
    for (std::size_t i = 0; i < 6 && at < length; ++i) {
        cells[i] = buffer + at;
        at += static_cast<int>(cells[i].size()) + 1;
    }
    return cells;
}

bool same_rule(const PrRule& a, const PrRule& b) { return pr_equal(&a, &b) != 0; }

PrRule registered_from(PrRule rule, const PrRule* old) {
    const std::string date = old ? std::string(old->registered) : today();
    std::snprintf(rule.registered, sizeof rule.registered, "%s", date.c_str());
    return rule;
}

RuleCells call_rule_cells(const CallRecord& call, const std::string& alias) {
    return {call.csm.value_or(""), call.user_code ? std::to_string(*call.user_code) : std::string(),
            call.encrypted && *call.encrypted && call.key && *call.key != 0 ? key_text(*call.key) : std::string(), without_ch(call.channel_label),
            !call.encrypted ? "" : *call.encrypted ? "ON" : "OFF", alias};
}

RuleCells merge_call_into_cells(const RuleCells& cells, const CallRecord& call) {
    RuleCells out = cells;
    out[1] = add_value(cells[1], call.user_code ? std::optional<std::string>(std::to_string(*call.user_code)) : std::nullopt, Normalise::UserCode);
    if (call.encrypted && *call.encrypted && call.key && *call.key != 0) out[2] = add_value(cells[2], key_text(*call.key), Normalise::Key);
    out[3] = add_value(cells[3], without_ch(call.channel_label), Normalise::Channel);
    if (cells[4] != "" && cells[4] != "任意" && call.encrypted && (cells[4] == "ON") != *call.encrypted) out[4] = "";
    return out;
}

std::string rule_summary(const PrRule& rule) {
    const RuleCells c = rule_cells(rule);
    std::vector<std::string> parts = {c[1].empty() ? "UC任意" : "UC" + c[1], c[3].empty() ? "ch任意" : "ch " + c[3], c[4].empty() ? "秘話任意" : "秘話" + c[4]};
    if (!c[2].empty()) parts.push_back("鍵" + c[2]);
    if (!c[5].empty()) parts.push_back(c[5]);
    std::string out;
    for (std::size_t i = 0; i < parts.size(); ++i) out += (i ? " / " : "") + parts[i];
    return out;
}

std::string rule_delete_text(const PrRule& rule) {
    static const char* const names[] = {"CSM", "UC", "秘話番号", "ch", "秘話", "備考"};
    const RuleCells c = rule_cells(rule);
    std::string out;
    for (std::size_t i = 0; i < 6; ++i) if (!c[i].empty()) out += (out.empty() ? "" : " / ") + std::string(names[i]) + " " + c[i];
    return out;
}

bool BulkProposal::covered() const {
    if (existing.empty()) return false;
    return std::all_of(calls.begin(), calls.end(), [&](const CallRecord& call) { return evaluate_call(call, existing) == VOk; });
}

BulkAction BulkProposal::default_action() const {
    if (existing.empty()) return {BulkAction::Add, 0};
    if (covered()) return {BulkAction::Skip, 0};
    return existing.size() == 1 ? BulkAction{BulkAction::Merge, 0} : BulkAction{BulkAction::Add, 0};
}

RuleCells BulkProposal::merged_cells(int index) const {
    RuleCells merged = rule_cells(existing[static_cast<std::size_t>(index)]);
    for (const auto& call : calls) merged = merge_call_into_cells(merged, call);
    return merged;
}

std::vector<std::pair<std::string, BulkAction>> BulkProposal::actions() const {
    std::vector<std::pair<std::string, BulkAction>> out;
    for (std::size_t i = 0; i < existing.size(); ++i)
        out.emplace_back(existing.size() > 1 ? "既存の行に統合: " + rule_summary(existing[i]) : std::string("既存の行に統合"),
                         BulkAction{BulkAction::Merge, static_cast<int>(i)});
    out.emplace_back("新しい行として追加", BulkAction{BulkAction::Add, 0});
    out.emplace_back("追加しない", BulkAction{BulkAction::Skip, 0});
    return out;
}

std::pair<std::string, std::string> BulkProposal::existing_text() const {
    if (existing.empty()) return {"なし", "このCSMの許可はまだありません"};
    std::string tip;
    for (std::size_t i = 0; i < existing.size(); ++i) tip += (i ? "\n" : "") + rule_summary(existing[i]);
    return {"既存の許可 " + std::to_string(existing.size()) + "件" + (covered() ? "（全件適合）" : ""), tip};
}

std::vector<BulkProposal> bulk_proposals(const std::vector<CallRecord>& calls, const std::map<std::string, std::string>& aliases,
                                         const std::function<std::vector<PrRule>(const std::string&)>& rules_for) {
    std::vector<std::string> order;
    std::map<std::string, std::vector<const CallRecord*>> groups;
    for (const auto& call : calls) {
        if (!call.csm || call.csm->empty()) continue;
        if (!groups.count(*call.csm)) order.push_back(*call.csm);
        groups[*call.csm].push_back(&call);
    }
    std::vector<BulkProposal> proposals;
    for (const auto& csm : order) {
        const auto& group = groups[csm];
        std::set<std::int64_t> user_codes, keys;
        std::set<std::optional<bool>> secrets;
        std::vector<std::string> channels;
        std::vector<std::string> seen_keys;
        for (const auto* call : group) {
            if (call->user_code) user_codes.insert(*call->user_code);
            if (call->encrypted && *call->encrypted && call->key && *call->key != 0) keys.insert(*call->key);
            if (call->encrypted) secrets.insert(call->encrypted);
            const std::string label = without_ch(call->channel_label);
            const std::string key = normalised(label, Normalise::Channel);
            if (std::find(seen_keys.begin(), seen_keys.end(), key) == seen_keys.end()) { seen_keys.push_back(key); channels.push_back(label); }
        }
        std::string uc, key_list, ch;
        for (auto v : user_codes) uc += (uc.empty() ? "" : ",") + std::to_string(v);
        for (auto v : keys) key_list += (key_list.empty() ? "" : ",") + key_text(v);
        std::sort(channels.begin(), channels.end());
        for (const auto& c : channels) ch += (ch.empty() ? "" : ",") + c;
        const auto alias = aliases.find(csm);
        BulkProposal proposal;
        proposal.cells = {csm, uc, key_list, ch, secrets.size() != 1 ? "" : **secrets.begin() ? "ON" : "OFF", alias == aliases.end() ? std::string() : alias->second};
        for (const auto* call : group) proposal.calls.push_back(*call);
        proposal.existing = rules_for(csm);
        proposals.push_back(std::move(proposal));
    }
    return proposals;
}

std::string bulk_intro(const std::vector<BulkProposal>& proposals, int skipped) {
    std::size_t calls = 0, existing = 0;
    for (const auto& p : proposals) { calls += p.calls.size(); if (!p.existing.empty()) ++existing; }
    std::string text = "選んだ交信 " + std::to_string(calls) + "件を、CSMごとに " + std::to_string(proposals.size()) +
                       "行にまとめました。「扱い」と内容を確認・修正して「実行」を押してください。空欄の項目は照合しません（任意）。";
    if (existing)
        text += "\nすでに許可がある無線機が " + std::to_string(existing) + "台あります。「既存の行に統合」はその行のUC・ch・秘話番号に今回の値を追記し、「追加しない」は登録しません。";
    if (skipped) text += "\nCSMが受信できていない交信 " + std::to_string(skipped) + "件は対象外です。";
    return text;
}

bool bulk_operations(const std::vector<BulkProposal>& proposals, const std::vector<BulkRow>& rows, const std::map<int, bool>& fields,
                     std::vector<BulkOperation>& operations, std::string& error) {
    operations.clear();
    std::vector<std::string> errors;
    for (std::size_t row = 0; row < proposals.size() && row < rows.size(); ++row) {
        const BulkProposal& proposal = proposals[row];
        const BulkRow& r = rows[row];
        if (r.action.kind == BulkAction::Skip) continue;
        const std::array<std::string, 4> values = {r.edits[0], r.edits[1], r.edits[2], r.edits[3] == "任意" ? std::string() : r.edits[3]};
        auto checked = [&](int index) { const auto it = fields.find(index); return it == fields.end() || it->second; };
        const RuleCells cells = {proposal.cells[0], checked(1) ? values[0] : "", checked(2) ? values[1] : "", checked(3) ? values[2] : "",
                                 checked(4) ? values[3] : "", r.edits[4]};
        std::string message;
        const auto rule = parse_rule(cells, "", message);
        if (!rule) {
            errors.push_back(std::to_string(row + 1) + "行目（CSM " + proposal.cells[0] + "）: " + message);
            continue;
        }
        BulkOperation op;
        if (r.action.kind == BulkAction::Merge) op.old_rule = proposal.existing[static_cast<std::size_t>(r.action.index)];
        op.new_rule = *rule;
        operations.push_back(std::move(op));
    }
    if (!errors.empty()) {
        error = "実行していません。";
        for (const auto& e : errors) error += "\n" + e;
        return false;
    }
    if (operations.empty()) { error = "すべて「追加しない」になっています。"; return false; }
    return true;
}

RuleResult change_rule_file(const std::string& path, const std::optional<PrRule>& old_rule, const std::optional<PrRule>& new_rule) {
    std::vector<std::string> errors;
    auto rules = load_rules(path, &errors);
    if (!errors.empty()) return {false, load_error_text(errors)};
    if (old_rule && find_rule(rules, *old_rule) < 0) return {false, "その許可は見つかりません（ほかで変更された可能性があります）。一覧を更新してください。"};
    if (new_rule && find_rule(rules, *new_rule) >= 0 && !(old_rule && same_rule(*new_rule, *old_rule))) return {false, "同じ内容の許可がすでにあります。"};
    if (!old_rule) rules.push_back(registered_from(*new_rule, nullptr));
    else if (!new_rule) rules.erase(rules.begin() + find_rule(rules, *old_rule));
    else {
        const auto index = static_cast<std::size_t>(find_rule(rules, *old_rule));
        const PrRule previous = rules[index];
        rules[index] = registered_from(*new_rule, &previous);   // keeps the row's own date
    }
    if (!save(path, rules)) return {false, "保存できませんでした"};
    const char* verb = !old_rule ? "追加" : !new_rule ? "削除" : "更新";
    return {true, std::string("許可を") + verb + "しました（CSM " + (new_rule ? new_rule : old_rule)->csm + "）"};
}

RuleResult apply_bulk_file(const std::string& path, const std::vector<BulkOperation>& operations) {
    std::vector<std::string> errors;
    auto rules = load_rules(path, &errors);
    if (!errors.empty()) return {false, load_error_text(errors)};
    std::set<std::string> missing;
    for (const auto& op : operations) if (op.old_rule && find_rule(rules, *op.old_rule) < 0) missing.insert(op.old_rule->csm);
    if (!missing.empty()) {
        std::string list;
        for (const auto& csm : missing) list += (list.empty() ? "" : "、") + csm;
        return {false, "統合先の許可が見つかりません（ほかで変更された可能性があります）: CSM " + list + "。一覧を更新してやり直してください。"};
    }
    int added = 0, merged = 0, skipped = 0;
    for (const auto& op : operations) {
        if (op.old_rule) {
            const auto index = static_cast<std::size_t>(find_rule(rules, *op.old_rule));
            if (find_rule(rules, op.new_rule) >= 0 && !same_rule(op.new_rule, *op.old_rule)) rules.erase(rules.begin() + static_cast<std::ptrdiff_t>(index));   // the merge result already exists
            else { const PrRule previous = rules[index]; rules[index] = registered_from(op.new_rule, &previous); }
            ++merged;
        } else if (find_rule(rules, op.new_rule) >= 0) ++skipped;
        else { rules.push_back(registered_from(op.new_rule, nullptr)); ++added; }
    }
    if (!(added || merged)) return {false, "追加する許可はありません（同じ内容がすでにあります）。"};
    if (!save(path, rules)) return {false, "保存できませんでした"};
    std::string parts;
    if (added) parts += std::to_string(added) + "件追加";
    if (merged) parts += (parts.empty() ? "" : "・") + std::to_string(merged) + "件を既存の行に統合";
    return {true, "許可を" + parts + "しました" + (skipped ? "（同じ内容の" + std::to_string(skipped) + "件は省きました）" : "")};
}

std::string report_text(bool ok, std::string message, const std::vector<int>& changed) {
    if (ok && !changed.empty()) {
        std::vector<std::pair<std::string, int>> moves;
        for (int verdict : changed) {
            const std::string label = verdict_label(verdict);
            auto it = std::find_if(moves.begin(), moves.end(), [&](const auto& m) { return m.first == label; });
            if (it == moves.end()) moves.emplace_back(label, 1); else ++it->second;
        }
        message += "。判定が変わった交信: ";
        for (std::size_t i = 0; i < moves.size(); ++i) message += (i ? "、" : "") + moves[i].first + " " + std::to_string(moves[i].second) + "件";
    }
    return message;
}

}  // namespace t98
