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
#include "usage_session.hpp"

#include <algorithm>
#include <cmath>
#include <ctime>
#include <filesystem>

extern "C" {
#include "key_store.h"
}
#include "u8fs.hpp"

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

const char* const kFilters[] = {"all", "alerts", "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM"};
const char* const kTabs[] = {"calls", "congestion", "rules", "quality", "sync"};
const int kRanges[] = {15, 60, 360, 1440};
const char* const kSorts[] = {"average", "now", "channel"};
const char* const kMetrics[] = {"loss", "fec", "valid", "crc"};
const int kQualityDays[] = {1, 7, 30};
const int kRuleFields = 6;

// the Python source's constant texts (app/usage_rule_edit.py)
const char* const kRuleColumns[] = {"CSM", "UC", "秘話番号", "ch", "秘話", "備考"};
const char* const kMergeTip = "UC・秘話番号・chにこの交信の値を追加し、秘話の指定が合わなければ「任意」にします。\n空欄（任意）の項目はそのままです。";
const char* const kBulkTip = "選んだ交信をCSMごとに1行の許可にまとめ、確認してから一度に追加します。\nUC・ch・秘話番号は選んだ交信の値をすべて並べ、秘話ON/OFFはそろっていれば指定します。";
const char* const kBulkColumns[] = {"扱い", "CSM", "既存", "UC", "秘話番号", "ch", "秘話", "備考", "交信数"};

bool one_of_text(const char* const* first, std::size_t n, const std::string& value) {
    for (std::size_t i = 0; i < n; ++i) if (value == first[i]) return true;
    return false;
}

bool is_int(const nlohmann::json& v) { return v.is_number_integer(); }

std::string local_text(double when, const char* format) {
    std::time_t moment = static_cast<std::time_t>(std::floor(when));
    std::tm local{};
    localtime_s(&local, &moment);
    char buffer[64];
    std::strftime(buffer, sizeof buffer, format, &local);
    return buffer;
}

std::string format_last_call(const std::optional<double>& last) { return last && *last != 0.0 ? local_text(*last, "%Y-%m-%d %H:%M") : "—"; }

long py_round(double v) { return static_cast<long>(std::nearbyint(v)); }
std::string percent_text(double v) { return std::to_string(py_round(v * 100)) + "%"; }

// numpy's float64 sum of a short contiguous array (pairwise: 8 interleaved partial sums from 8 elements on)
double numpy_sum(const std::vector<double>& a) {
    const std::size_t n = a.size();
    if (n < 8) { double r = 0.0; for (double v : a) r += v; return r; }
    double r[8];
    for (int i = 0; i < 8; ++i) r[i] = a[static_cast<std::size_t>(i)];
    std::size_t i;
    for (i = 8; i < n - (n % 8); i += 8) for (int k = 0; k < 8; ++k) r[k] += a[i + static_cast<std::size_t>(k)];
    double res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (; i < n; ++i) res += a[i];
    return res;
}

std::string without_ch(std::string s) {
    for (auto at = s.find(" CH"); at != std::string::npos; at = s.find(" CH")) s.erase(at, 3);
    return s;
}

json strings(const RuleCells& c, std::size_t from = 0) {
    json out = json::array();
    for (std::size_t i = from; i < c.size(); ++i) out.push_back(c[i]);
    return out;
}

RuleCells request_cells(const nlohmann::json& request, std::size_t count = 6) {
    const auto it = request.find("cells");
    if (it == request.end() || !it->is_array() || it->size() != count) throw UsageError("Invalid permit rule");
    RuleCells cells;
    for (std::size_t i = 0; i < count; ++i) {
        if (!(*it)[i].is_string() || (*it)[i].get_ref<const std::string&>().size() > 512) throw UsageError("Invalid permit rule");
        if (i < 6) cells[i] = (*it)[i].get<std::string>();
    }
    return cells;
}

}  // namespace

// ------------------------------------------------------------------------------------------------ rule files text
json UsageSession::rules_loaded_text(const std::vector<std::string>& errors) const {
    const std::string path = usage.rules_path();
    std::error_code ec;
    std::string text = std::filesystem::exists(P(path), ec) ? std::to_string(usage.monitor.rules.size()) + "件を読み込みました（" + path + "）"
                                                              : "許可リストは未作成です（保存先: " + path + "）";
    if (!errors.empty()) {
        text += "\n読み込めなかった行: ";
        for (std::size_t i = 0; i < errors.size(); ++i) text += (i ? " / " : "") + errors[i];
    }
    return {{"text", text}, {"error", !errors.empty()}};
}

void UsageSession::reload_rules(const std::string& note) {
    std::vector<std::string> errors;
    usage.load_rules(&errors);
    ++rules_version;
    rules_status = rules_loaded_text(errors);
    if (!note.empty()) rules_status["text"] = rules_status["text"].get<std::string>() + "　— " + note;
}

std::vector<int> UsageSession::rules_file_changed() {
    std::vector<std::string> errors;
    std::vector<int> changed;
    usage.load_rules(&errors, &changed);
    ++rules_version;
    rules_status = rules_loaded_text(errors);
    rules_status["text"] = rules_status["text"].get<std::string>() + "　— 交信一覧での変更を反映しました";
    return changed;
}

bool UsageSession::after_feed(const std::vector<CallRecord>& alerts, double monotonic_now) {
    const std::string tab = view ? view->tab : "";
    double refresh = UsageRefreshSec;
    if (tab == "congestion") refresh = CongestionRefreshSec;
    else if (tab == "rules") refresh = RulesRefreshSec;
    else if (tab == "quality" || tab == "sync") refresh = QualityRefreshSec;
    return !alerts.empty() || (view && monotonic_now - published_ >= refresh);
}

// ------------------------------------------------------------------------------------------------------- status
json UsageSession::usage_row(const CallRecord& call, double now) {
    const double duration = !call.ended ? std::max(0.0, now - call.started) : call.duration();
    auto key_text = [&](std::int64_t key) { char out[16]; t98_key_format(key, out); return std::string(out); };
    const std::string key = !call.key ? "—" : call.key_estimated ? key_text(*call.key) + "(推定)" : key_text(*call.key);
    shown_.emplace_back(call.uid, call);
    char uc[32] = "", seconds[32];
    if (call.user_code) std::snprintf(uc, sizeof uc, "%03lld", static_cast<long long>(*call.user_code));
    std::snprintf(seconds, sizeof seconds, "%.0f", duration);
    const auto alias = usage.aliases.find(call.csm.value_or(""));
    std::string reasons;
    for (std::size_t i = 0; i < call.reasons.size(); ++i) reasons += (i ? " / " : "") + call.reasons[i];
    if (reasons.empty()) reasons = call.rule_note;
    return {{"id", call.uid}, {"start", local_text(call.started, "%H:%M:%S")}, {"ch", without_ch(call.channel_label)},
            {"csm", call.csm && !call.csm->empty() ? *call.csm : "—"}, {"alias", alias == usage.aliases.end() ? "" : alias->second},
            {"uc", call.data ? "データ" : !call.user_code ? "—" : uc},
            {"secret", call.data ? "DQPSK" : !call.encrypted ? "—" : *call.encrypted ? "ON" : "OFF"}, {"key", key},
            {"verdict", verdict_name(call.verdict)}, {"verdict_label", verdict_label(call.verdict)}, {"reasons", reasons},
            {"seconds", seconds}, {"alert", call.verdict == VViolation || call.verdict == VUnregistered}};
}

std::vector<CallRecord> UsageSession::selected_calls() const {
    std::vector<CallRecord> calls;
    for (const auto& [id, call] : shown_)   // ids in display order: the shown rows, filtered by the selection
        if (std::find(selected_.begin(), selected_.end(), id) != selected_.end()) calls.push_back(call);
    return calls;
}

json UsageSession::permit_status_panel() {
    const auto calls = selected_calls();
    const CallRecord* call = calls.empty() ? nullptr : &calls[0];
    std::vector<PrRule> rules;
    if (call && call->csm && !call->csm->empty()) rules = usage.monitor.rules_for(*call->csm);
    permit_rules_ = rules;
    std::string caption;
    if (!call) caption = "PERMIT — 交信を選ぶと、そのCSMの許可設定を表示します";
    else if (!call->csm || call->csm->empty()) caption = "PERMIT — この交信はCSMが受信できていないため、許可と照合できません";
    else {
        const auto alias = usage.aliases.find(*call->csm);
        const auto stats = usage.stats.get(*call->csm);
        caption = "PERMIT — CSM " + *call->csm + (alias != usage.aliases.end() && !alias->second.empty() ? "（" + alias->second + "）" : "") + "  通話 " +
                  std::to_string(stats.first) + "回・最終 " + format_last_call(stats.second) + "  の許可設定 " + std::to_string(rules.size()) + "件" +
                  (rules.empty() ? "（未登録）" : "");
    }
    json rows = json::array();
    for (const auto& rule : rules) {
        std::vector<std::string> reasons;
        const int verdict = evaluate_call(*call, {rule}, &reasons);
        const RuleCells cells = rule_cells(rule);
        std::string joined;
        for (std::size_t i = 0; i < reasons.size(); ++i) joined += (i ? " / " : "") + reasons[i];
        json shown = json::array({cells[0], cells[1], cells[2], cells[3], cells[4].empty() ? "任意" : cells[4], rule.note});
        rows.push_back({{"cells", shown}, {"edit", strings(cells)},
                        {"match", verdict == VOk ? "一致" : joined.empty() ? std::string(verdict_label(verdict)) : joined},
                        {"tint", verdict == VOk ? "ok" : verdict == VViolation ? "violation" : "other"}, {"delete", rule_delete_text(rule)}});
    }
    int with_csm = 0;
    for (const auto& c : calls) if (c.csm && !c.csm->empty()) ++with_csm;
    json column_names = json::array(), fields = json::array(), secret = json::array({"任意", "ON", "OFF"});
    for (const char* name : kRuleColumns) column_names.push_back(name);
    column_names.push_back("この交信との照合");
    fields.push_back(json::array({"CSM", "無線機のCSM"}));
    fields.push_back(json::array({"UC", "0〜511。空欄は任意、複数は 12,13"}));
    fields.push_back(json::array({"秘話番号", "1〜32767。秘話の交信だけ照合。空欄は任意"}));
    fields.push_back(json::array({"ch", "3R15 などのch名か MHz。空欄は任意、複数は 3R15,3R16"}));
    const auto alias = call && call->csm ? usage.aliases.find(*call->csm) : usage.aliases.end();
    json add = nullptr;
    if (call && call->csm && !call->csm->empty()) add = strings(call_rule_cells(*call, alias == usage.aliases.end() ? "" : alias->second));
    return {{"caption", caption}, {"rows", rows}, {"columns", column_names}, {"selected", calls.size()}, {"with_csm", with_csm},
            {"csm", call ? (call->csm ? json(*call->csm) : json(nullptr)) : json("")}, {"fields", fields}, {"secret_choices", secret},
            {"merge_tip", kMergeTip}, {"bulk_tip", kBulkTip}, {"add", add}};
}

json UsageSession::bulk_status() const {
    if (!bulk_) return nullptr;
    const auto& proposals = bulk_->first;
    json rows = json::array();
    for (const auto& p : proposals) {
        const auto existing = p.existing_text();
        json actions = json::array(), cells = json::object();
        for (const auto& [label, action] : p.actions()) {
            actions.push_back(json::array({label, action.text()}));
            cells[action.text()] = strings(action.kind == BulkAction::Merge ? p.merged_cells(action.index) : p.cells, 1);
        }
        rows.push_back({{"csm", p.cells[0]}, {"existing", existing.first}, {"existing_tip", existing.second}, {"has_existing", !p.existing.empty()},
                        {"actions", actions}, {"default", p.default_action().text()}, {"cells", cells}, {"calls", p.calls.size()}});
    }
    json column_names = json::array(), fields = json::array();
    for (const char* c : kBulkColumns) column_names.push_back(c);
    fields.push_back(json::array({"UC", 1}));
    fields.push_back(json::array({"秘話番号", 2}));
    fields.push_back(json::array({"ch", 3}));
    fields.push_back(json::array({"秘話ON/OFF", 4}));
    return {{"intro", bulk_intro(proposals, bulk_->second)}, {"columns", column_names}, {"fields", fields}, {"rows", rows}};
}

json UsageSession::rules_view() const {
    json rows = json::array(), info = json::object();
    for (const auto& rule : usage.monitor.rules) {
        const RuleCells c = rule_cells(rule);
        json row = strings(c);
        row.push_back(rule.registered[0] ? json(std::string(rule.registered)) : json(nullptr));
        rows.push_back(row);
        const auto stats = usage.stats.get(rule.csm);
        const auto alias = usage.aliases.find(rule.csm);
        info[rule.csm] = json::array({alias == usage.aliases.end() ? "" : alias->second, stats.first, format_last_call(stats.second)});
    }
    std::string examples;
    const auto now_columns = columns ? columns() : std::vector<UsageColumn>();
    for (std::size_t i = 0; i < now_columns.size() && i < 6; ++i) examples += (i ? ", " : "") + without_ch(now_columns[i].label());
    return {{"version", rules_version}, {"saves", rules_saves}, {"rows", rows}, {"info", info}, {"status", rules_status}, {"path", usage.rules_path()},
            {"ch_example", examples.empty() ? "" : "例: " + examples + " …"}};
}

json UsageSession::congestion_status(const UsageView& v, double now) const {
    const int minutes = v.range;
    struct Row { std::string label; ChannelLoad load; bool receiving; };
    std::vector<ChannelLoad> loads;
    if (!usage.channel_ids.empty()) loads = usage.tracker.loads(now, minutes);
    std::vector<Row> rows;
    for (const auto& load : loads) {
        const auto it = usage.labels.find(static_cast<int>(load.channel_id));
        rows.push_back({it == usage.labels.end() ? std::to_string(load.channel_id) : it->second, load, usage.open_ids.count(static_cast<int>(load.channel_id)) > 0});
    }
    if (v.active_only) rows.erase(std::remove_if(rows.begin(), rows.end(), [](const Row& r) { return !(r.load.calls || r.load.average > 0 || r.receiving); }), rows.end());
    if (v.sort == "average")
        std::stable_sort(rows.begin(), rows.end(), [](const Row& a, const Row& b) {
            return a.load.average != b.load.average ? a.load.average > b.load.average : a.load.channel_id < b.load.channel_id; });
    else if (v.sort == "now")
        std::stable_sort(rows.begin(), rows.end(), [](const Row& a, const Row& b) {
            if (a.load.now != b.load.now) return a.load.now > b.load.now;
            if (a.load.average != b.load.average) return a.load.average > b.load.average;
            return a.load.channel_id < b.load.channel_id; });
    const int bins = std::min(CongestionBins, minutes);
    std::vector<long> edges;
    for (int i = 0; i <= bins; ++i) edges.push_back(py_round(static_cast<double>(minutes) * i / bins));
    auto strip = [&](const std::vector<double>& shares) {
        json out = json::array();
        for (std::size_t k = 0; k + 1 < edges.size(); ++k) {
            std::vector<double> watched;
            for (long m = edges[k]; m < edges[k + 1] && m < static_cast<long>(shares.size()); ++m)
                if (!std::isnan(shares[static_cast<std::size_t>(m)])) watched.push_back(shares[static_cast<std::size_t>(m)]);
            out.push_back(watched.empty() ? -1 : static_cast<int>(py_round(numpy_sum(watched) / static_cast<double>(watched.size()) * 100)));
        }
        return out;
    };
    const ChannelLoad* busiest = nullptr;
    for (const auto& l : loads) if (!busiest || l.average > busiest->average) busiest = &l;
    double used_sum = 0;
    int used = 0;
    long total_calls = 0;
    for (const auto& l : loads) { total_calls += l.calls; if (l.calls || l.average > 0) { used_sum += l.average; ++used; } }
    json out_rows = json::array();
    for (const auto& r : rows) {
        const auto& l = r.load;
        out_rows.push_back({{"label", r.label}, {"receiving", r.receiving}, {"now", py_round(l.now * 100)}, {"average", py_round(l.average * 100)},
                            {"peak", py_round(l.peak * 100)}, {"low", py_round(l.low * 100)}, {"calls", l.calls}, {"noise", py_round(l.noise * 100)},
                            {"peak_minute", l.peak_minute && *l.peak_minute != 0.0 ? local_text(*l.peak_minute, "%H:%M") : "-"}, {"minutes", strip(l.minutes)}});
    }
    json edges_json = json::array();
    for (long e : edges) edges_json.push_back(e);
    const bool has_busiest = busiest && busiest->average > 0;
    json busiest_label = "—";
    if (has_busiest) {
        const auto it = usage.labels.find(static_cast<int>(busiest->channel_id));
        busiest_label = it == usage.labels.end() ? json(busiest->channel_id) : json(it->second);
    }
    return {{"range", minutes}, {"edges", edges_json}, {"start", (static_cast<long long>(now) / 60 - minutes + 1) * 60}, {"onair", usage.open_ids.size()},
            {"busiest", busiest_label}, {"busiest_avg", has_busiest ? percent_text(busiest->average) : "—"},
            {"overall", used ? percent_text(used_sum / used) : "—"}, {"calls", total_calls}, {"rows", out_rows}};
}

json UsageSession::status(double now, double monotonic_now) {
    const bool enabled = usage.enabled;
    std::map<std::string, std::int64_t> counts;
    std::vector<const CallRecord*> live;
    if (enabled) {
        for (const auto& [verdict, n] : usage.monitor.counts()) counts[verdict_name(verdict)] = n;
        live = usage.monitor.live();
        for (const auto* call : live) ++counts[verdict_name(call->verdict)];
    }
    json counts_json = json::object();
    for (const auto& [name, n] : counts) counts_json[name] = n;
    json result = {{"enabled", enabled}, {"notify", usage.notify_alerts}, {"cooldown", usage.cooldown_minutes}, {"live", live.size()},
                   {"counts", counts_json}, {"log_dir", usage.log_dir()}};
    if (!view) return result;
    published_ = monotonic_now;
    const UsageView& v = *view;
    if (v.tab == "congestion") result["congestion"] = congestion_status(v, now);
    else if (v.tab == "rules") result["rules"] = rules_view();
    else if (v.tab == "quality") result["quality"] = quality_status(v, now);
    else if (v.tab == "sync") result["sync"] = sync_status(v.sync_days, now);
    else if (v.tab == "calls") {
        shown_.clear();
        std::vector<const CallRecord*> history;
        if (enabled) history = usage.monitor.history();
        if (v.filter == "alerts")
            history.erase(std::remove_if(history.begin(), history.end(), [](const CallRecord* c) {
                return !(c->verdict == VViolation || c->verdict == VUnregistered || c->verdict == VUnverified); }), history.end());
        else if (v.filter != "all")
            history.erase(std::remove_if(history.begin(), history.end(), [&](const CallRecord* c) { return v.filter != verdict_name(c->verdict); }), history.end());
        json live_rows = json::array(), history_rows = json::array();
        for (const auto* call : live) live_rows.push_back(usage_row(*call, now));
        for (std::size_t i = 0; i < history.size() && i < static_cast<std::size_t>(UsageRows); ++i) history_rows.push_back(usage_row(*history[i], now));
        result["view"] = v.filter;
        result["history_total"] = history.size();
        result["live_calls"] = live_rows;
        result["history"] = history_rows;
        result["permit"] = permit_status_panel();
        result["permit_status"] = permit_status;
        result["rule_merge"] = rule_merge;
        result["bulk"] = bulk_status();
    }
    if (report_) result["report"] = report_status();
    return result;
}

// ----------------------------------------------------------------------------------------------------- requests
void UsageSession::permit_answer(bool ok, const std::string& text, const std::vector<int>& changed, const std::string& dialog) {
    permit_status = {{"text", report_text(ok, text, changed)}, {"error", !ok}, {"saves", permit_status["saves"].get<int>() + 1}, {"dialog", ok ? "" : dialog}};
}

void UsageSession::permit_change(const std::string& action, const nlohmann::json& request) {
    const std::string dialog = action.substr(std::string("usage_rule_").size());
    std::optional<PrRule> old_rule, new_rule;
    if (action != "usage_rule_add") {
        const auto index = request.find("index");
        if (index == request.end() || !is_int(*index) || index->get<long long>() < 0 || index->get<long long>() >= static_cast<long long>(permit_rules_.size()))
            throw UsageError("その許可は見つかりません。一覧を更新してください。");
        old_rule = permit_rules_[static_cast<std::size_t>(index->get<long long>())];
    }
    if (action != "usage_rule_delete") {
        const RuleCells cells = request_cells(request);
        std::string error;
        new_rule = parse_rule({cells[0], cells[1], cells[2], cells[3], cells[4] == "任意" ? std::string() : cells[4], cells[5]}, "", error);
        if (!new_rule) { permit_answer(false, error, {}, dialog); return; }
        if (old_rule && same_rule(*new_rule, *old_rule)) { permit_answer(true, "変更はありません。", {}, ""); return; }
    }
    const auto result = change_rule_file(usage.rules_path(), old_rule, new_rule);
    permit_answer(result.ok, result.message, result.ok ? rules_file_changed() : std::vector<int>(), dialog);
}

void UsageSession::bulk_apply(const nlohmann::json& request) {
    if (!bulk_) throw UsageError("まとめて許可に追加の画面が開いていません。");
    const auto& proposals = bulk_->first;
    const auto rows = request.find("rows"), fields = request.find("fields");
    if (rows == request.end() || !rows->is_array() || rows->size() != proposals.size() || fields == request.end() || !fields->is_array() || fields->size() != 4)
        throw UsageError("Invalid bulk request");
    for (const auto& f : *fields) if (!f.is_boolean()) throw UsageError("Invalid bulk request");
    std::vector<BulkRow> parsed;
    for (std::size_t i = 0; i < proposals.size(); ++i) {
        const auto& row = (*rows)[i];
        if (!row.is_object() || !row.contains("action") || !row["action"].is_string()) throw UsageError("Invalid bulk request");
        bool found = false;
        BulkRow out;
        for (const auto& [label, action] : proposals[i].actions())
            if (action.text() == row["action"].get<std::string>()) { out.action = action; found = true; }
        if (!found) throw UsageError("Invalid bulk request");
        const RuleCells cells = request_cells(row, 5);
        for (std::size_t k = 0; k < 5; ++k) out.edits[k] = cells[k];
        parsed.push_back(out);
    }
    std::map<int, bool> checked;
    for (int k = 0; k < 4; ++k) checked[k + 1] = (*fields)[static_cast<std::size_t>(k)].get<bool>();
    std::vector<BulkOperation> operations;
    std::string error;
    if (!bulk_operations(proposals, parsed, checked, operations, error)) { permit_answer(false, error, {}, "bulk"); return; }
    const auto result = apply_bulk_file(usage.rules_path(), operations);
    permit_answer(result.ok, result.message, result.ok ? rules_file_changed() : std::vector<int>(), "bulk");
    if (result.ok) bulk_.reset();
}

bool UsageSession::save_rules(const nlohmann::json& rows) {
    if (!rows.is_array() || rows.size() > 10000) throw UsageError("Invalid permit list");
    std::vector<PrRule> rules;
    std::vector<std::string> errors;
    int number = 0;
    for (const auto& row : rows) {
        ++number;
        if (!row.is_array() || row.size() != static_cast<std::size_t>(kRuleFields + 1)) throw UsageError("Invalid permit list row");
        for (int i = 0; i < kRuleFields; ++i)
            if (!row[static_cast<std::size_t>(i)].is_string() || row[static_cast<std::size_t>(i)].get_ref<const std::string&>().size() > 512)
                throw UsageError("Invalid permit list row");
        const auto& registered = row[static_cast<std::size_t>(kRuleFields)];
        if (!(registered.is_null() || (registered.is_string() && registered.get_ref<const std::string&>().size() <= 512))) throw UsageError("Invalid permit list row");
        RuleCells cells;
        for (std::size_t i = 0; i < 6; ++i) cells[i] = row[i].get<std::string>();
        auto blank = [](const std::string& s) { return s.find_first_not_of(" \t\r\n\v\f") == std::string::npos; };
        if (blank(cells[0]) && blank(cells[1]) && blank(cells[2]) && blank(cells[3]) && blank(cells[5])) continue;
        std::string error;
        auto rule = parse_rule(cells, registered.is_null() ? std::string() : registered.get<std::string>(), error);
        if (!rule) { errors.push_back(std::to_string(number) + "行目: " + error); continue; }
        rules.push_back(registered.is_null() ? registered_from(*rule, nullptr) : *rule);
    }
    if (!errors.empty()) {
        std::string text = "保存していません。";
        for (const auto& e : errors) text += "\n" + e;
        rules_status = {{"text", text}, {"error", true}};
        return false;
    }
    const std::string path = usage.rules_path();
    if (pr_save(path.c_str(), rules.data(), static_cast<int>(rules.size())) != 0) {
        rules_status = {{"text", "保存できませんでした"}, {"error", true}};
        return false;
    }
    usage.monitor.set_rules(rules);
    usage.note_rules_saved();
    ++rules_version;
    rules_status = {{"text", std::to_string(rules.size()) + "件を保存して適用しました（" + path + "）"}, {"error", false}};
    return true;
}

bool UsageSession::apply(const std::string& action, const nlohmann::json& request) {
    if (action == "usage_view") {
        const auto open = request.find("open");
        if (open == request.end() || !open->is_boolean()) throw UsageError("Invalid usage view");
        if (!open->get<bool>()) { view.reset(); return true; }
        UsageView v;
        auto text = [&](const char* key, std::string& into) {
            const auto it = request.find(key);
            if (it == request.end()) return;
            if (!it->is_string()) throw UsageError("Invalid usage view");
            into = it->get<std::string>();
        };
        auto number = [&](const char* key, int& into) {
            const auto it = request.find(key);
            if (it == request.end()) return;
            if (!is_int(*it)) throw UsageError("Invalid usage view");
            const auto value = it->get<long long>();
            if (value < -1000000 || value > 1000000) throw UsageError("Invalid usage view");
            into = static_cast<int>(value);
        };
        auto flag = [&](const char* key, bool& into) {
            const auto it = request.find(key);
            if (it == request.end()) return;
            if (!it->is_boolean()) throw UsageError("Invalid usage view");
            into = it->get<bool>();
        };
        text("filter", v.filter); text("tab", v.tab); text("sort", v.sort); text("group", v.group); text("metric", v.metric); text("search", v.search);
        number("range", v.range); number("days", v.days); number("sync_days", v.sync_days); number("min_calls", v.min_calls);
        flag("active_only", v.active_only); flag("measured_only", v.measured_only); flag("shared_axis", v.shared_axis); flag("shared_level", v.shared_level);
        const auto selected = request.find("selected");
        if (selected != request.end() && !selected->is_null()) {
            if (!selected->is_string() || selected->get_ref<const std::string&>().size() > 64) throw UsageError("Invalid usage view");
            v.selected = selected->get<std::string>();
        }
        if (!one_of_text(kFilters, 7, v.filter) || !one_of_text(kTabs, 5, v.tab) || !std::count(std::begin(kRanges), std::end(kRanges), v.range) ||
            !one_of_text(kSorts, 3, v.sort) || !std::count(std::begin(kQualityDays), std::end(kQualityDays), v.days) ||
            !std::count(std::begin(kQualityDays), std::end(kQualityDays), v.sync_days) || (v.group != "csm" && v.group != "ch") ||
            !one_of_text(kMetrics, 4, v.metric) || v.search.size() > 256 || v.min_calls < 0 || v.min_calls > 9999)
            throw UsageError("Invalid usage view");
        if (columns) {
            const auto now_columns = columns();
            std::vector<std::int64_t> ids;
            for (const auto& c : now_columns) ids.push_back(c.channel_id);
            if (ids != usage.channel_ids) usage.set_columns(now_columns);   // as the Qt window does when opened: the saved congestion history loads
        }
        view = v;
        return true;
    }
    if (action == "usage_select") {
        const auto ids = request.find("ids");
        if (ids == request.end() || !ids->is_array() || ids->size() > 10000) throw UsageError("Invalid selection");
        std::vector<std::int64_t> parsed;
        for (const auto& i : *ids) { if (!is_int(i)) throw UsageError("Invalid selection"); parsed.push_back(i.get<std::int64_t>()); }
        selected_ = parsed;
        return true;
    }
    if (action == "usage_rule_add" || action == "usage_rule_edit" || action == "usage_rule_delete") { permit_change(action, request); return true; }
    if (action == "usage_rule_merge") {
        const RuleCells cells = request_cells(request);
        const auto calls = selected_calls();
        if (calls.empty()) throw UsageError("交信を選んでください。");
        rule_merge = {{"saves", rule_merge["saves"].get<int>() + 1}, {"cells", strings(merge_call_into_cells(cells, calls[0]))}};
        return true;
    }
    if (action == "usage_bulk_open") {
        const auto selected = selected_calls();
        std::vector<CallRecord> calls;
        for (const auto& c : selected) if (c.csm && !c.csm->empty()) calls.push_back(c);
        if (calls.empty()) throw UsageError("CSMが受信できている交信を選んでください。");
        auto proposals = bulk_proposals(calls, usage.aliases, [&](const std::string& csm) { return usage.monitor.rules_for(csm); });
        bulk_ = std::make_pair(std::move(proposals), static_cast<int>(selected.size() - calls.size()));
        return true;
    }
    if (action == "usage_bulk_close") { bulk_.reset(); return true; }
    if (action == "usage_bulk_apply") { bulk_apply(request); return true; }
    if (action == "usage_rules_save") {
        struct Count { std::int64_t& n; ~Count() { ++n; } } count{rules_saves};
        const auto it = request.find("rows");
        save_rules(it == request.end() ? nlohmann::json(nullptr) : nlohmann::json(*it));
        return true;
    }
    if (action == "usage_rules_reload") { reload_rules(""); return true; }
    if (action == "usage_reset") { usage.monitor.reset_counts(); return true; }
    if (action == "usage_report") { report_open(request); return true; }
    if (action == "usage_report_export") { report_export(request); return true; }
    if (action == "usage_play") {
        const auto id = request.find("id");
        const auto found = id == request.end() || !is_int(*id) ? shown_.end()
                           : std::find_if(shown_.begin(), shown_.end(), [&](const auto& row) { return row.first == id->get<std::int64_t>(); });
        if (found == shown_.end()) throw UsageError("その交信は一覧から消えました。");
        const std::string path = find_recording(usage.data_dir_of_public(), found->second);
        if (path.empty())
            message = found->second.data ? "π/4-DQPSKのデータ通信には音声の録音がありません。"
                                         : "この交信の録音が見つかりません（自動録音がオフ、または最短録音時間・録音するCRC成功率の条件を満たさず保存されなかった可能性があります）。";
        else if (open_recording) open_recording(path);
        return true;
    }
    if (action == "usage") {
        bool changed = false;
        const auto enabled = request.find("enabled"), notify = request.find("notify"), cooldown = request.find("cooldown");
        if (enabled != request.end()) {
            if (!enabled->is_boolean()) throw UsageError("Invalid usage monitor option");
            usage.set_enabled(enabled->get<bool>());
            if (set_preference) set_preference("usage_monitor_enabled", enabled->get<bool>());
            changed = true;
        }
        if (notify != request.end()) {
            if (!notify->is_boolean()) throw UsageError("Invalid usage monitor option");
            usage.notify_alerts = notify->get<bool>();
            if (set_preference) set_preference("usage_notify_enabled", notify->get<bool>());
            changed = true;
        }
        if (cooldown != request.end()) {
            if (!is_int(*cooldown) || cooldown->get<long long>() < 0 || cooldown->get<long long>() > 240) throw UsageError("Invalid usage monitor option");
            usage.cooldown_minutes = static_cast<int>(cooldown->get<long long>());
            if (set_preference) set_preference("usage_alert_cooldown_min", static_cast<int>(cooldown->get<long long>()));
            changed = true;
        }
        if (!changed) throw UsageError("Invalid usage monitor option");
        return true;
    }
    return false;
}

}  // namespace t98
