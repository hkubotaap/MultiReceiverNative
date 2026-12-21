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
#include "usage_monitor.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <sstream>

extern "C" {
#include "call_log.h"
}
#include "u8fs.hpp"

namespace t98 {
namespace {

std::int64_t next_uid = 0;

using json = nlohmann::json;
namespace fs = std::filesystem;

const double kCallEndGapSec = 2.0;
const char* const kDataStatus = "DQPSK";
const char* const kRulesFile = "permit_rules.csv";
const char* const kLogDirectory = "monitor";
const char* const kStatsFile = "radio_stats.json";
const char* const kAliasFile = "csm_alias.csv";

// MANUAL_KEY_STATUSES / ESTIMATED_KEY_STATUSES of usage_monitor.py
bool manual_key_status(const std::string& s) { return s == "Manual Key"; }
bool estimated_key_status(const std::string& s) { return s == "Current Key Verified" || s == "Global Cache Hit" || s == "Full Search Hit"; }

const char* const kLogHeader[CL_FIELDS] = {"開始", "秒", "ch", "MHz", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由", "種別",
                                           "受信レベル(dB)", "CRC(%)", "受信80ms数", "内部欠落80ms数", "欠落未記録数",
                                           "音声20ms数", "FEC信頼不可20ms数", "割当不明20ms数", "FEC未確認20ms数", "最長内部欠落ms"};

std::string join_reasons(const std::vector<std::string>& reasons) {
    std::string out;
    for (std::size_t i = 0; i < reasons.size(); ++i) out += (i ? " / " : "") + reasons[i];
    return out;
}

PrChannel name_channel(const std::string& text) {
    PrChannel c;
    std::memset(&c, 0, sizeof c);
    std::snprintf(c.text, sizeof c.text, "%s", text.c_str());
    return c;
}

PrChannel hz_channel(double frequency) {
    PrChannel c;
    std::memset(&c, 0, sizeof c);
    c.is_hz = 1;
    c.hz = static_cast<std::int64_t>(std::nearbyint(frequency));   // Python round(): half to even
    return c;
}

// column_keys
std::vector<PrChannel> column_keys(const UsageColumn& column) {
    std::vector<PrChannel> keys;
    keys.push_back(name_channel((column.group == "CH" ? std::string() : column.group) + std::to_string(column.number)));
    if (column.frequency_hz && *column.frequency_hz != 0.0) keys.push_back(hz_channel(*column.frequency_hz));
    return keys;
}

bool python_true(const json& v) {
    if (v.is_null()) return false;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0.0;
    if (v.is_array() || v.is_object()) return !v.empty();
    return true;
}

// CallStat in (0, 1): Python's equality also takes True/False and 0.0/1.0
std::optional<bool> call_stat(const json& v) {
    double n;
    if (v.is_boolean()) n = v.get<bool>() ? 1 : 0;
    else if (v.is_number()) n = v.get<double>();
    else return std::nullopt;
    if (n == 0.0) return false;
    if (n == 1.0) return true;
    return std::nullopt;
}

ClCall to_cl(const CallRecord& call) {
    ClCall c;
    std::memset(&c, 0, sizeof c);
    std::snprintf(c.label, sizeof c.label, "%s", call.channel_label.c_str());
    c.has_freq = call.frequency_hz.has_value();
    c.frequency_hz = call.frequency_hz.value_or(0.0);
    c.started = call.started;
    c.last_open = call.last_open;
    c.has_csm = call.csm.has_value();
    if (call.csm) std::snprintf(c.csm, sizeof c.csm, "%s", call.csm->c_str());
    c.has_uc = call.user_code.has_value();
    c.user_code = call.user_code.value_or(0);
    c.encrypted = call.encrypted ? (*call.encrypted ? 1 : 0) : -1;
    c.has_key = call.key.has_value();
    c.key = call.key.value_or(0);
    c.key_estimated = call.key_estimated;
    c.verdict = call.verdict;
    std::snprintf(c.reasons, sizeof c.reasons, "%s", join_reasons(call.reasons).c_str());
    c.data = call.data;
    c.level_sum = call.level_sum;
    c.crc_sum = call.crc_sum;
    c.level_count = call.level_count;
    c.crc_count = call.crc_count;
    c.has_reception = call.reception.has_value();
    if (call.reception) for (int i = 0; i < 8; ++i) c.reception[i] = (*call.reception)[static_cast<std::size_t>(i)];
    return c;
}

CallRecord from_cl(const ClCall& c) {
    CallRecord call;
    call.channel_label = c.label;
    if (c.has_freq) call.frequency_hz = c.frequency_hz;
    call.started = c.started;
    call.last_open = c.last_open;
    if (c.has_csm) call.csm = std::string(c.csm);
    if (c.has_uc) call.user_code = c.user_code;
    if (c.encrypted >= 0) call.encrypted = c.encrypted == 1;
    if (c.has_key) call.key = c.key;
    call.key_estimated = c.key_estimated != 0;
    call.data = c.data != 0;
    call.level_sum = c.level_sum;
    call.crc_sum = c.crc_sum;
    call.level_count = c.level_count;
    call.crc_count = c.crc_count;
    if (c.has_reception) {
        std::array<std::int64_t, 8> r{};
        for (int i = 0; i < 8; ++i) r[static_cast<std::size_t>(i)] = c.reception[i];
        call.reception = r;
    }
    for (int i = 0; i < c.channel_count; ++i) call.channel_keys.push_back(c.channels[i]);
    call.ended = true;
    call.alerted = true;
    return call;
}

// csv.writer(...).writerow with QUOTE_MINIMAL and "\r\n"
void write_csv_row(std::string& out, const std::vector<std::string>& fields) {
    for (std::size_t i = 0; i < fields.size(); ++i) {
        if (i) out += ',';
        const std::string& f = fields[i];
        const bool quote = f.find_first_of(",\"\r\n") != std::string::npos || (fields.size() == 1 && f.empty());
        if (!quote) { out += f; continue; }
        out += '"';
        for (char ch : f) { if (ch == '"') out += '"'; out += ch; }
        out += '"';
    }
    out += "\r\n";
}

std::vector<std::string> split_nul(const char* buffer, int length) {
    std::vector<std::string> out;
    int start = 0;
    for (int i = 0; i < length; ++i)
        if (buffer[i] == 0) { out.emplace_back(buffer + start, static_cast<std::size_t>(i - start)); start = i + 1; }
    return out;
}

// The first CSV line as fields (a header never holds a quoted line break)
std::vector<std::string> parse_csv_line(const std::string& line) {
    std::vector<std::string> fields(1);
    bool quoted = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char ch = line[i];
        if (quoted) {
            if (ch == '"') { if (i + 1 < line.size() && line[i + 1] == '"') { fields.back() += '"'; ++i; } else quoted = false; }
            else fields.back() += ch;
        } else if (ch == '"') quoted = true;
        else if (ch == ',') fields.emplace_back();
        else fields.back() += ch;
    }
    return fields;
}

bool read_file(const fs::path& path, std::string& out) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return false;
    out.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    return true;
}

// _upgrade_log_header: an older day's header is extended to the current one, the rows kept
void upgrade_log_header(const fs::path& path) {
    std::string content;
    if (!read_file(path, content)) return;
    std::size_t end = content.find('\n');
    if (end == std::string::npos) end = content.size();
    std::string first = content.substr(0, end);
    if (first.compare(0, 3, "\xEF\xBB\xBF") == 0) first.erase(0, 3);
    while (!first.empty() && (first.back() == '\r' || first.back() == ' ' || first.back() == '\t')) first.pop_back();
    while (!first.empty() && (first.front() == ' ' || first.front() == '\t')) first.erase(0, 1);
    const auto header = parse_csv_line(first);
    if (header.size() == CL_FIELDS) {
        bool same = true;
        for (std::size_t i = 0; i < header.size(); ++i) same = same && header[i] == kLogHeader[i];
        if (same) return;
    }
    if (header.empty() || header.size() > CL_FIELDS) return;
    for (std::size_t i = 0; i < header.size(); ++i) if (header[i] != kLogHeader[i]) return;
    std::string rest = end < content.size() ? content.substr(end + 1) : std::string();
    std::vector<std::string> fields(kLogHeader, kLogHeader + CL_FIELDS);
    std::string text = "\xEF\xBB\xBF";
    write_csv_row(text, fields);
    text += rest;
    const fs::path temporary = path.parent_path() / (path.filename().string() + ".upgrade.tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) return;
        out.write(text.data(), static_cast<std::streamsize>(text.size()));
        if (!out) return;
    }
    std::error_code ec;
    fs::rename(temporary, path, ec);
    if (ec) fs::remove(temporary, ec);
}

long long count_lines(const fs::path& path) {
    std::ifstream in(path, std::ios::binary);
    long long n = 0;
    std::string line;
    while (std::getline(in, line)) ++n;
    return n;
}

}  // namespace

std::string UsageColumn::label() const {
    char buffer[64];
    if (group != "CH") std::snprintf(buffer, sizeof buffer, "%s CH%02d", group.c_str(), number);
    else std::snprintf(buffer, sizeof buffer, "CH %02d", number);
    return buffer;
}

const char* verdict_name(int verdict) {
    static const char* const names[] = {"PENDING", "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM"};
    return verdict >= 0 && verdict < 6 ? names[verdict] : "PENDING";
}

const char* verdict_label(int verdict) {
    static const char* const labels[] = {"確認中", "適合", "違反", "未登録", "未確定", "CSM不明"};
    return verdict >= 0 && verdict < 6 ? labels[verdict] : "確認中";
}

std::optional<ReceptionSnapshot> validated_reception(const json& value) {
    static const char* const keys[] = {"received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown", "max_gap_ms"};
    if (!value.is_object()) return std::nullopt;
    ReceptionSnapshot s;
    const auto session = value.find("session");
    if (session == value.end() || !session->is_string() || session->get_ref<const std::string&>().empty()) return std::nullopt;
    s.session = session->get<std::string>();
    for (int i = 0; i < 8; ++i) {
        const auto it = value.find(keys[i]);
        if (it == value.end() || !it->is_number_integer() || it->get<long long>() < 0) return std::nullopt;
        if (i < 7) s.counts[i] = it->get<long long>(); else s.max_gap_ms = it->get<long long>();
    }
    if (s.counts[4] > s.counts[3] || s.counts[2] > s.counts[0]) return std::nullopt;
    for (const char* key : {"started", "updated"}) {
        const auto it = value.find(key);
        if (it == value.end() || !it->is_number() || !std::isfinite(it->get<double>())) return std::nullopt;
    }
    s.started = value["started"].get<double>();
    s.updated = value["updated"].get<double>();
    if (s.updated < s.started) return std::nullopt;
    const auto csm = value.find("csm");
    if (csm == value.end() || !csm->is_string()) return std::nullopt;
    s.csm = csm->get<std::string>();
    return s;
}

void CallRecord::add_reception(const json& snapshot_json, bool allow_new) {
    const auto snapshot = validated_reception(snapshot_json);
    if (data || !snapshot) return;
    if (!snapshot->csm.empty() && csm && !csm->empty() && snapshot->csm != *csm) return;
    if (snapshot->updated < started - .5 || snapshot->started < started - .5) return;
    if (!allow_new && !reception_sessions.empty() && !reception_sessions.count(snapshot->session)) return;
    const auto previous = reception_sessions.find(snapshot->session);
    if (previous != reception_sessions.end() && snapshot->counts[0] < previous->second.counts[0]) return;
    reception_sessions[snapshot->session] = *snapshot;
    std::array<std::int64_t, 8> total{};
    for (const auto& [id, q] : reception_sessions) {
        for (std::size_t i = 0; i < 7; ++i) total[i] += q.counts[i];
        total[7] = std::max(total[7], q.max_gap_ms);
    }
    reception = total;
}

void CallRecord::add_quality(const json& level_db, const json& crc_percent) {
    if (level_db.is_number() && std::isfinite(level_db.get<double>())) { level_sum += level_db.get<double>(); ++level_count; }
    if (crc_percent.is_number() && std::isfinite(crc_percent.get<double>())) { crc_sum += crc_percent.get<double>(); ++crc_count; }
}

// ---------------------------------------------------------------------------------------------------- UsageMonitor
int evaluate_call(const CallRecord& call, const std::vector<PrRule>& candidates, std::vector<std::string>* reasons_out, std::string* note_out) {
    PrCall pc;
    std::memset(&pc, 0, sizeof pc);
    pc.has_csm = call.csm.has_value();
    pc.ended = call.ended;
    pc.data = call.data;
    pc.has_uc = call.user_code.has_value();
    pc.user_code = call.user_code.value_or(0);
    pc.encrypted = call.encrypted ? (*call.encrypted ? 1 : 0) : -1;
    pc.has_key = call.key.has_value();
    pc.key = call.key.value_or(0);
    pc.key_estimated = call.key_estimated;
    pc.channel_count = static_cast<int>(std::min<std::size_t>(call.channel_keys.size(), PR_CHANNELS));
    for (int i = 0; i < pc.channel_count; ++i) pc.channels[i] = call.channel_keys[static_cast<std::size_t>(i)];
    char reasons[4096], note[PR_TEXT];
    int count = 0;
    const int verdict = pr_evaluate(&pc, candidates.data(), static_cast<int>(candidates.size()), reasons, sizeof reasons, &count, note, sizeof note);
    if (reasons_out) {
        int at = 0;
        for (int i = 0; i < count; ++i) at += static_cast<int>(std::strlen(reasons + at)) + 1;
        *reasons_out = split_nul(reasons, at);
    }
    if (note_out) *note_out = note;
    return verdict;
}

void UsageMonitor::judge(CallRecord& call) const {
    static const std::vector<PrRule> none;
    const std::vector<PrRule>* candidates = &none;
    if (call.csm) {
        const auto it = by_csm_.find(*call.csm);
        if (it != by_csm_.end()) candidates = &it->second;
    }
    call.verdict = evaluate_call(call, *candidates, &call.reasons, &call.rule_note);
}

std::vector<int> UsageMonitor::set_rules(std::vector<PrRule> new_rules) {
    rules = std::move(new_rules);
    by_csm_.clear();
    for (const auto& rule : rules) by_csm_[rule.csm].push_back(rule);
    std::vector<int> changed;
    auto rejudge = [&](CallRecord& call) {
        const int before = call.verdict;
        judge(call);
        if (call.verdict != before) changed.push_back(call.verdict);
    };
    for (auto& call : calls) rejudge(call);
    for (auto& call : finished) rejudge(call);
    return changed;
}

std::vector<PrRule> UsageMonitor::rules_for(const std::string& csm) const {
    const auto it = by_csm_.find(csm);
    return it == by_csm_.end() ? std::vector<PrRule>() : it->second;
}

std::map<int, std::int64_t> UsageMonitor::counts() const {
    std::map<int, std::int64_t> result;
    for (const auto& call : finished) ++result[call.verdict];
    if (noise_total) result[VNoCsm] = noise_total;
    return result;
}

std::vector<const CallRecord*> UsageMonitor::history() const {
    std::vector<const CallRecord*> all;
    for (const auto& call : finished) all.push_back(&call);
    for (const auto& call : noise) all.push_back(&call);
    std::stable_sort(all.begin(), all.end(), [](const CallRecord* a, const CallRecord* b) { return a->started > b->started; });
    return all;
}

std::vector<const CallRecord*> UsageMonitor::live() const {
    std::vector<const CallRecord*> all;
    for (const auto& call : calls) all.push_back(&call);
    std::stable_sort(all.begin(), all.end(), [](const CallRecord* a, const CallRecord* b) { return a->started > b->started; });
    return all;
}

void UsageMonitor::keep(const CallRecord& call) {
    if (call.verdict == VNoCsm) {
        noise.push_front(call);
        ++noise_total;
        while (noise.size() > noise_history_size) noise.pop_back();
    } else {
        finished.push_front(call);
        while (finished.size() > history_size) finished.pop_back();
    }
}

CallRecord UsageMonitor::finish(int channel_id) {
    const auto it = std::find_if(calls.begin(), calls.end(), [&](const CallRecord& c) { return c.channel_id == channel_id; });
    CallRecord call = std::move(*it);
    calls.erase(it);
    call.ended = true;
    judge(call);
    keep(call);
    return call;
}

void UsageMonitor::update(const std::map<int, ChannelView>& channels, const std::vector<UsageColumn>& columns, double now,
                          std::vector<CallRecord>& alerts, std::vector<CallRecord>& ended) {
    auto live_call = [&](int id) {
        return std::find_if(calls.begin(), calls.end(), [&](const CallRecord& c) { return c.channel_id == id; });
    };
    for (const auto& [channel_id, view] : channels) {
        if (!(view.rx_status.is_string() && view.rx_status == "OPEN")) {
            const auto it = live_call(channel_id);
            if (it != calls.end()) it->add_reception(view.reception_quality, false);
            continue;
        }
        const UsageColumn* column = nullptr;
        for (const auto& c : columns) if (c.channel_id == channel_id) { column = &c; break; }
        const json empty = json::object();
        const json& sacch = python_true(view.sacch) ? view.sacch : empty;
        const bool data = view.audio_status.is_string() && view.audio_status == kDataStatus;
        const std::string view_csm = view.csm.is_string() ? view.csm.get<std::string>() : std::string();
        auto it = live_call(channel_id);
        if (it != calls.end() && (now - it->last_open > kCallEndGapSec || it->data != data ||
                                  (!view_csm.empty() && it->csm && !it->csm->empty() && view_csm != *it->csm))) {
            it->add_reception(view.reception_quality, false);
            ended.push_back(finish(channel_id));
            it = calls.end();
        }
        if (it == calls.end()) {
            CallRecord call;
            call.uid = ++next_uid;
            call.channel_id = channel_id;
            char fallback[32];
            std::snprintf(fallback, sizeof fallback, "CH %02d", channel_id);
            call.channel_label = column ? column->label() : fallback;
            if (column) call.frequency_hz = column->frequency_hz;
            call.started = call.last_open = now;
            call.channel_keys = column ? column_keys(*column) : std::vector<PrChannel>{name_channel(std::to_string(channel_id))};
            call.data = data;
            calls.push_back(std::move(call));
            it = calls.end() - 1;
        }
        CallRecord& call = *it;
        call.last_open = now;
        if (!view_csm.empty()) call.csm = view_csm;
        const auto user_code = sacch.find("UserCode");
        if (user_code != sacch.end() && !user_code->is_null() && user_code->is_number_integer()) call.user_code = user_code->get<std::int64_t>();
        const auto stat = sacch.find("CallStat");
        if (stat != sacch.end()) if (const auto value = call_stat(*stat)) call.encrypted = *value;
        if (view.audio_status.is_string() && (view.audio_status == "Key required" || view.audio_status == "Replaying from start"))
            call.encrypted = true;
        call.add_quality(view.signal_db, data ? json(nullptr) : view.crc_percent);
        call.add_reception(view.reception_quality);
        if (call.encrypted && *call.encrypted && python_true(view.secret_key) && view.secret_key.is_number_integer()) {
            const std::string status = view.secret_status.is_string() ? view.secret_status.get<std::string>() : std::string();
            if (manual_key_status(status)) { call.key = view.secret_key.get<std::int64_t>(); call.key_estimated = false; }
            else if (estimated_key_status(status) && (!call.key || call.key_estimated)) {
                call.key = view.secret_key.get<std::int64_t>();
                call.key_estimated = true;
            }
        }
        judge(call);
        if ((call.verdict == VViolation || call.verdict == VUnregistered) && !call.alerted) {
            call.alerted = true;
            alerts.push_back(call);
        }
    }
    std::vector<int> expired;
    for (const auto& call : calls) if (now - call.last_open > kCallEndGapSec) expired.push_back(call.channel_id);
    for (int id : expired) ended.push_back(finish(id));
}

std::vector<CallRecord> UsageMonitor::finish_all() {
    std::vector<int> ids;
    for (const auto& call : calls) ids.push_back(call.channel_id);
    std::vector<CallRecord> result;
    for (int id : ids) result.push_back(finish(id));
    return result;
}

void UsageMonitor::restore(std::vector<CallRecord> restored) {
    for (auto& call : restored) {
        call.uid = ++next_uid;
        call.ended = true;
        call.alerted = true;
        judge(call);
        keep(call);
    }
}

void UsageMonitor::reset_counts() {
    finished.clear();
    noise.clear();
    noise_total = 0;
}

// ------------------------------------------------------------------------------------------------------- files
std::string call_log_path(const std::string& directory, double wall_time) {
    std::time_t moment = static_cast<std::time_t>(std::floor(wall_time));
    std::tm local{};
    localtime_s(&local, &moment);
    char name[48];
    std::strftime(name, sizeof name, "usage_%Y-%m-%d.csv", &local);
    return U(P(directory) / name);
}

bool append_call_log(const std::string& directory, const CallRecord& call, double wall_start, const std::map<std::string, std::string>& aliases) {
    std::error_code ec;
    fs::create_directories(P(directory), ec);
    const fs::path path = P(call_log_path(directory, wall_start));
    const bool is_new = !fs::exists(path, ec);
    if (!is_new) upgrade_log_header(path);
    ClCall c = to_cl(call);
    const auto alias = aliases.find(call.csm.value_or(""));
    char buffer[8192];
    const int length = cl_row(&c, wall_start, alias == aliases.end() ? "" : alias->second.c_str(), buffer, sizeof buffer);
    if (length < 0) return false;
    std::string text;
    if (is_new) {
        text = "\xEF\xBB\xBF";
        write_csv_row(text, std::vector<std::string>(kLogHeader, kLogHeader + CL_FIELDS));
    }
    write_csv_row(text, split_nul(buffer, length));
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) return false;
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    return static_cast<bool>(out);
}

std::vector<CallRecord> read_call_log(const std::string& path) {
    std::vector<CallRecord> calls;
    ClLog* log = cl_open(path.c_str());
    if (!log) return calls;
    ClCall c;
    while (cl_next(log, &c)) calls.push_back(from_cl(c));
    cl_close(log);
    return calls;
}

std::vector<PrRule> load_rules(const std::string& path, std::vector<std::string>* errors) {
    std::vector<PrRule> rules;
    if (errors) errors->clear();
    std::error_code ec;
    if (!fs::exists(P(path), ec)) return rules;
    rules.resize(static_cast<std::size_t>(count_lines(P(path)) + 1));
    std::vector<char> text(1 << 16);
    int error_count = 0;
    const int n = pr_load(path.c_str(), rules.data(), static_cast<int>(rules.size()), text.data(), static_cast<int>(text.size()), &error_count);
    if (n < 0) { rules.clear(); return rules; }
    rules.resize(static_cast<std::size_t>(n));
    if (errors) {
        int at = 0;
        for (int i = 0; i < error_count; ++i) {
            errors->emplace_back(text.data() + at);
            at += static_cast<int>(std::strlen(text.data() + at)) + 1;
        }
    }
    return rules;
}

std::map<std::string, std::string> load_csm_aliases(const std::string& path) {
    std::map<std::string, std::string> aliases;
    std::string content;
    if (!read_file(P(path), content)) return aliases;
    if (content.compare(0, 3, "\xEF\xBB\xBF") == 0) content.erase(0, 3);
    // csv.DictReader over the non-blank, non-comment lines
    std::vector<std::string> header;
    std::istringstream stream(content);
    std::string line;
    bool first = true;
    auto trim = [](std::string s) {
        const auto b = s.find_first_not_of(" \t\r\n");
        const auto e = s.find_last_not_of(" \t\r\n");
        return b == std::string::npos ? std::string() : s.substr(b, e - b + 1);
    };
    while (std::getline(stream, line)) {
        while (!line.empty() && line.back() == '\r') line.pop_back();
        if (trim(line).empty() || line.find_first_not_of(" \t") == std::string::npos || line[line.find_first_not_of(" \t")] == '#') continue;
        const auto fields = parse_csv_line(line);
        if (first) { header = fields; first = false; continue; }
        std::string csm, alias;
        for (std::size_t i = 0; i < header.size() && i < fields.size(); ++i) {
            if (header[i] == "csm") csm = trim(fields[i]);
            else if (header[i] == "alias") alias = trim(fields[i]);
        }
        if (!csm.empty() && !alias.empty()) aliases[csm] = alias;
    }
    return aliases;
}

// ---------------------------------------------------------------------------------------------------- RadioStats
void RadioStats::add(const CallRecord& call) {
    if (!call.csm || call.csm->empty()) return;
    auto& entry = calls.try_emplace(*call.csm, std::make_pair<std::int64_t, double>(0, 0.0)).first->second;
    ++entry.first;
    entry.second = std::max(entry.second, call.last_open);
}

std::pair<std::int64_t, std::optional<double>> RadioStats::get(const std::string& csm) const {
    const auto it = calls.find(csm);
    if (it == calls.end()) return {0, std::nullopt};
    return {it->second.first, it->second.second};
}

RadioStats RadioStats::from_logs(const std::string& log_dir) {
    RadioStats stats;
    std::vector<fs::path> paths;
    std::error_code ec;
    for (fs::directory_iterator it(P(log_dir), ec), end; !ec && it != end; it.increment(ec)) {
        const std::string name = it->path().filename().string();
        if (name.size() > 10 && name.compare(0, 6, "usage_") == 0 && name.compare(name.size() - 4, 4, ".csv") == 0) paths.push_back(it->path());
    }
    std::sort(paths.begin(), paths.end());
    for (const auto& path : paths)
        for (const auto& call : read_call_log(U(path))) stats.add(call);
    return stats;
}

RadioStats RadioStats::load(const std::string& path, const std::string& log_dir, bool build) {
    std::string content;
    if (read_file(P(path), content)) {
        try {
            const json data = json::parse(content);
            RadioStats stats;
            for (const auto& [csm, entry] : data.at("calls").items()) {
                if (!entry.is_array() || entry.size() != 2) throw std::runtime_error("shape");
                stats.calls[csm] = {static_cast<std::int64_t>(entry[0].get<double>()), entry[1].get<double>()};
            }
            return stats;
        } catch (const std::exception&) {}
    }
    RadioStats stats = from_logs(log_dir);
    if (build) stats.save(path);
    return stats;
}

bool RadioStats::save(const std::string& path) const {
    std::string text = "{\"version\": 1, \"calls\": {";
    bool first = true;
    for (const auto& [csm, entry] : calls) {
        if (!first) text += ", ";
        first = false;
        text += json(csm).dump() + ": [" + std::to_string(entry.first) + ", " + json(entry.second).dump() + "]";
    }
    text += "}}";
    std::error_code ec;
    const fs::path target = P(path);
    fs::create_directories(target.parent_path(), ec);
    const fs::path temporary = target.parent_path() / (target.filename().string() + ".tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out.write(text.data(), static_cast<std::streamsize>(text.size()));
        if (!out) return false;
    }
    fs::rename(temporary, target, ec);
    if (ec) { fs::remove(temporary, ec); return false; }
    return true;
}

// ------------------------------------------------------------------------------------------------ UsageRecorder
UsageRecorder::UsageRecorder(std::function<std::string()> data_dir_of, Notify notify, bool enabled_, bool notify_alerts_, int cooldown)
    : enabled(enabled_), notify_alerts(notify_alerts_), cooldown_minutes(cooldown), data_dir_of_(std::move(data_dir_of)), notify_(std::move(notify)) {
    stats = RadioStats::load(stats_path(), log_dir());
}

std::string UsageRecorder::log_dir() const { return U((P(data_dir_of_()) / kLogDirectory).make_preferred()); }
std::string UsageRecorder::stats_path() const { return U(P(log_dir()) / kStatsFile); }
std::string UsageRecorder::occupancy_path() const { return U(P(log_dir()) / "occupancy.npz"); }
std::string UsageRecorder::rules_path() const { return U((P(data_dir_of_()) / kRulesFile).make_preferred()); }

UsageRecorder::StampPair UsageRecorder::file_stamp() const {
    auto stamp = [](const fs::path& path) -> std::optional<std::pair<long long, long long>> {
        std::error_code ec;
        const auto time = fs::last_write_time(path, ec);
        if (ec) return std::nullopt;
        const auto size = fs::file_size(path, ec);
        if (ec) return std::nullopt;
        return std::make_pair(static_cast<long long>(time.time_since_epoch().count()), static_cast<long long>(size));
    };
    const fs::path rules = P(rules_path());
    return {stamp(rules), stamp(rules.parent_path() / kAliasFile)};
}

std::size_t UsageRecorder::load_rules(std::vector<std::string>* errors, std::vector<int>* changed) {
    const std::string path = rules_path();
    rules_stamp_ = file_stamp();
    auto rules = t98::load_rules(path, errors);
    aliases = load_csm_aliases(U(P(path).parent_path() / kAliasFile));
    const std::size_t count = rules.size();
    auto moved = monitor.set_rules(std::move(rules));
    if (changed) *changed = std::move(moved);
    return count;
}

bool UsageRecorder::rules_file_changed(double now) {
    if (now - rules_checked_ < RulesCheckSec) return false;
    rules_checked_ = now;
    return !rules_stamp_ || file_stamp() != *rules_stamp_;
}

void UsageRecorder::restore_history() {
    monitor.restore(read_call_log(call_log_path(log_dir(), static_cast<double>(std::time(nullptr)))));
}

void UsageRecorder::log_calls(const std::vector<CallRecord>& calls) {
    bool counted = false;
    for (const auto& call : calls) {
        append_call_log(log_dir(), call, call.started, aliases);
        if (call.csm && !call.csm->empty()) { stats.add(call); counted = true; }
    }
    if (counted) stats.save(stats_path());
}

void UsageRecorder::set_columns(const std::vector<UsageColumn>& new_columns) {
    std::vector<std::int64_t> ids;
    for (const auto& c : new_columns) ids.push_back(c.channel_id);
    columns = new_columns;
    labels.clear();
    for (const auto& c : new_columns) {
        std::string label = c.label();
        for (auto at = label.find(" CH"); at != std::string::npos; at = label.find(" CH")) label.erase(at, 3);   // str.replace(" CH", "")
        labels[c.channel_id] = label;
    }
    if (ids != channel_ids) {
        if (!channel_ids.empty()) save_state();
        channel_ids = ids;
        tracker.reset(ids);
        tracker.load(occupancy_path());
    }
}

void UsageRecorder::save_state(double monotonic) {
    saved_at_ = monotonic;
    if (channel_ids.empty()) return;
    tracker.save(occupancy_path());
}

std::vector<CallRecord> UsageRecorder::feed(const std::map<int, ChannelView>& channels, const std::vector<UsageColumn>& new_columns, double now,
                                            bool receiving, double monotonic) {
    if (!enabled) return {};
    {
        std::vector<std::int64_t> ids;
        for (const auto& c : new_columns) ids.push_back(c.channel_id);
        if (ids != channel_ids) set_columns(new_columns);   // like the Python, the columns are only taken when the channel set changes
    }
    open_ids.clear();
    for (const auto& [id, view] : channels) if (view.rx_status.is_string() && view.rx_status == "OPEN") open_ids.insert(id);
    if (receiving) {
        // A CSM or CRC-checked SACCH confirms a real transmission (noise can fake a sync word)
        std::vector<std::int64_t> open(open_ids.begin(), open_ids.end()), confirmed;
        for (int id : open_ids) {
            const ChannelView& view = channels.at(id);
            const bool csm = view.csm.is_string() ? !view.csm.get_ref<const std::string&>().empty() : !view.csm.is_null();
            const bool sacch = view.sacch.is_object() ? !view.sacch.empty() : (!view.sacch.is_null());
            if (csm || sacch) confirmed.push_back(id);
        }
        tracker.update(open, now, &confirmed);
    } else {
        tracker.pause();
    }
    if (monotonic - saved_at_ >= StateSaveSec) save_state(monotonic);
    std::vector<CallRecord> alerts, ended;
    monitor.update(channels, columns, now, alerts, ended);
    log_calls(ended);
    if (notify_alerts) for (const auto& call : alerts) alert(call, now);
    return alerts;
}

bool UsageRecorder::alert(const CallRecord& call, double now) {
    const auto key = std::make_tuple(call.csm.value_or(""), call.verdict, call.reasons);
    const double cooldown = cooldown_minutes * 60.0;
    const auto last = alert_last_.find(key);
    if (cooldown != 0.0 && last != alert_last_.end() && now - last->second < cooldown) {
        ++alert_suppressed_[key];
        return false;
    }
    int held = 0;
    const auto suppressed = alert_suppressed_.find(key);
    if (suppressed != alert_suppressed_.end()) { held = suppressed->second; alert_suppressed_.erase(suppressed); }
    alert_last_[key] = now;
    const auto alias = aliases.find(call.csm.value_or(""));
    const std::string alias_text = alias == aliases.end() ? std::string() : alias->second;
    const std::string who = call.csm && !call.csm->empty() ? "CSM " + *call.csm + (alias_text.empty() ? "" : "（" + alias_text + "）") : "CSM不明";
    notify_(std::string("利用監視: ") + verdict_label(call.verdict) + "  " + call.channel_label,
            who + "  ·  " + join_reasons(call.reasons) + (held ? "  （前回の通知から同じ内容 ほか" + std::to_string(held) + "件）" : ""));
    return true;
}

bool UsageRecorder::set_enabled(bool value) {
    if (value == enabled) return false;
    enabled = value;
    if (!value) {
        log_calls(monitor.finish_all());
        tracker.pause();
        open_ids.clear();
    }
    return true;
}

std::vector<CallRecord> UsageRecorder::finish_live_calls() {
    auto ended = monitor.finish_all();
    if (!ended.empty()) log_calls(ended);
    return ended;
}

}  // namespace t98
