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
// The usage session's 受信品質, 通話の頭 and レポート出力 tabs, the monitor's switches and 録音を再生
// (core/ui/controller.py _usage_status's quality / sync / report parts, _report_*, app/usage_views.sync_view, usage_monitor.find_recording).
#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <set>

#include "u8fs.hpp"
#include "usage_session.hpp"

namespace t98 {
namespace {

using json = nlohmann::ordered_json;
namespace fs = std::filesystem;

const char* const kPresets[] = {"今日", "昨日", "直近7日", "今月", "先月", "期間を指定"};
const char* const kSyncKinds[] = {"csm", "crc_fail", "noise", "none"};
const char* const kSyncLabels[] = {"CSM取得", "CRC不合格", "雑音のみ", "同期バーストなし"};
const double kRecordingMatchSec = 3.0;

// proleptic Gregorian day numbers (days from 1970-01-01), for the date arithmetic of the report presets
long long days_from_civil(int y, int m, int d) {
    y -= m <= 2;
    const long long era = (y >= 0 ? y : y - 399) / 400;
    const unsigned yoe = static_cast<unsigned>(y - era * 400);
    const unsigned doy = (153 * static_cast<unsigned>(m + (m > 2 ? -3 : 9)) + 2) / 5 + static_cast<unsigned>(d) - 1;
    const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + static_cast<long long>(doe) - 719468;
}

void civil_from_days(long long z, int& y, int& m, int& d) {
    z += 719468;
    const long long era = (z >= 0 ? z : z - 146096) / 146097;
    const unsigned doe = static_cast<unsigned>(z - era * 146097);
    const unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    y = static_cast<int>(static_cast<long long>(yoe) + era * 400);
    const unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    const unsigned mp = (5 * doy + 2) / 153;
    d = static_cast<int>(doy - (153 * mp + 2) / 5 + 1);
    m = static_cast<int>(mp < 10 ? mp + 3 : mp - 9);
    y += m <= 2;
}

bool valid_day(int y, int m, int d) {
    if (y < 1 || y > 9999 || m < 1 || m > 12 || d < 1) return false;
    int ry, rm, rd;
    civil_from_days(days_from_civil(y, m, d), ry, rm, rd);
    return ry == y && rm == m && rd == d;
}

std::string iso_text(int y, int m, int d) {
    char buffer[16];
    std::snprintf(buffer, sizeof buffer, "%04d-%02d-%02d", y, m, d);
    return buffer;
}

double local_midnight(int y, int m, int d) {
    std::tm t{};
    t.tm_year = y - 1900;
    t.tm_mon = m - 1;
    t.tm_mday = d;
    t.tm_isdst = -1;
    return static_cast<double>(std::mktime(&t));
}

std::string local_text(double when, const char* format) {
    std::time_t moment = static_cast<std::time_t>(std::floor(when));
    std::tm local{};
    localtime_s(&local, &moment);
    char buffer[64];
    std::strftime(buffer, sizeof buffer, format, &local);
    return buffer;
}

// usage_report.period_text
std::string period_text(double since, double until) {
    const std::string first = local_text(since, "%Y-%m-%d"), last = local_text(until - 1, "%Y-%m-%d");
    return first == last ? first : first + " ～ " + last;
}

// str.lower().split() on the text of the search box: ASCII letters are lowered, ASCII white space and U+3000 separate the words
std::vector<std::string> search_terms(const std::string& text) {
    std::vector<std::string> terms;
    std::string word;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
        const bool ideographic_space = c == 0xE3 && i + 2 < text.size() && static_cast<unsigned char>(text[i + 1]) == 0x80 && static_cast<unsigned char>(text[i + 2]) == 0x80;
        if (c == ' ' || (c >= 9 && c <= 13) || (c >= 0x1c && c <= 0x1f) || ideographic_space) {
            if (!word.empty()) { terms.push_back(word); word.clear(); }
            if (ideographic_space) i += 2;
        } else word += static_cast<char>(c >= 'A' && c <= 'Z' ? c + 32 : c);
    }
    if (!word.empty()) terms.push_back(word);
    return terms;
}

}  // namespace

UsageSession::UsageSession(UsageRecorder& recorder) : usage(recorder), quality_(qv_new()) { rules_status = rules_loaded_text({}); }

// -------------------------------------------------------------------------------------------------- 受信品質
json UsageSession::quality_status(const UsageView& v, double now) {
    const auto terms = search_terms(v.search);
    std::vector<const char*> words;
    for (const auto& t : terms) words.push_back(t.c_str());
    std::vector<const char*> pairs;
    for (const auto& [csm, alias] : usage.aliases) { pairs.push_back(csm.c_str()); pairs.push_back(alias.c_str()); }
    const std::string log_dir = usage.log_dir();
    char* text = qv_view(quality_.get(), log_dir.c_str(), now, v.days, v.group == "ch", v.metric.c_str(), words.empty() ? nullptr : words.data(),
                         static_cast<int>(words.size()), v.min_calls, v.measured_only, v.shared_axis, v.shared_level,
                         v.selected && !v.selected->empty() ? v.selected->c_str() : nullptr, pairs.empty() ? nullptr : pairs.data(),
                         static_cast<int>(usage.aliases.size()));
    if (!text) throw std::bad_alloc();
    json out = json::parse(text);
    qv_free_text(text);
    return out;
}

// --------------------------------------------------------------------------------------------------- 通話の頭
json UsageSession::sync_status(int days, double now) {
    if (!plan_ready_) {
        plan_ready_ = true;
        if (bands)
            for (const auto& band : bands())
                for (const auto& info : band.channels) {   // PLAN_BY_FREQUENCY.setdefault: the first band that has the frequency
                    if (std::any_of(plan_labels_.begin(), plan_labels_.end(), [&](const auto& p) { return p.first == info.frequency_hz; })) continue;
                    plan_labels_.emplace_back(info.frequency_hz, (info.group.empty() || info.group == "CH") ? "CH" + std::string(info.channel_number < 10 ? "0" : "") + std::to_string(info.channel_number)
                                                                                                         : info.group + " CH" + std::string(info.channel_number < 10 ? "0" : "") + std::to_string(info.channel_number));
                }
    }
    const double since = now - days * 86400.0;
    const std::string first_day = local_text(since, "%Y-%m-%d");
    std::vector<fs::path> files;
    std::error_code ec;
    for (fs::directory_iterator it(P(usage.log_dir()), ec), end; !ec && it != end; it.increment(ec)) {
        const std::string name = it->path().filename().string();
        if (name.compare(0, 5, "sync_") == 0 && name.size() > 11 && name.compare(name.size() - 6, 6, ".jsonl") == 0 &&
            name.substr(5, name.size() - 11) >= first_day)
            files.push_back(it->path());
    }
    std::sort(files.begin(), files.end());
    std::map<std::string, std::int64_t> overall;
    std::vector<std::pair<std::int64_t, std::map<std::string, std::int64_t>>> by_frequency;   // insertion order, like the Python dict
    std::int64_t mid_calls = 0, mid_csm = 0;
    for (const auto& path : files) {
        std::ifstream in(path, std::ios::binary);
        std::string line;
        while (std::getline(in, line)) {
            nlohmann::json record;
            try { record = nlohmann::json::parse(line); } catch (const std::exception&) { continue; }
            if (!record.is_object() || !record.contains("kind") || !record["kind"].is_string()) continue;
            const std::string kind = record["kind"].get<std::string>();
            if (std::find(std::begin(kSyncKinds), std::end(kSyncKinds), kind) == std::end(kSyncKinds)) continue;
            const auto t = record.find("t");
            const double when = t == record.end() ? 0.0 : t->is_number() ? t->get<double>() : -1e300;
            if (!(when >= since)) continue;
            ++overall[kind];
            std::int64_t frequency = 0;
            if (record.contains("freq") && record["freq"].is_number()) frequency = static_cast<std::int64_t>(record["freq"].get<double>());
            auto at = std::find_if(by_frequency.begin(), by_frequency.end(), [&](const auto& p) { return p.first == frequency; });
            if (at == by_frequency.end()) { by_frequency.emplace_back(frequency, std::map<std::string, std::int64_t>()); at = by_frequency.end() - 1; }
            ++at->second[kind];
            const auto mid = record.find("mid");
            if (mid != record.end() && ((mid->is_number() && mid->get<double>() != 0) || (mid->is_boolean() && mid->get<bool>()) ||
                                        (mid->is_string() && !mid->get_ref<const std::string&>().empty()))) {
                ++mid_calls;
                const auto mc = record.find("mid_csm");
                if (mc != record.end() && ((mc->is_boolean() && mc->get<bool>()) || (mc->is_number() && mc->get<double>() != 0))) ++mid_csm;
            }
        }
    }
    std::int64_t total = 0;
    for (const auto& [kind, n] : overall) total += n;
    auto share = [](std::int64_t n, std::int64_t count) {
        if (!count) return std::string("—");
        char buffer[32];
        std::snprintf(buffer, sizeof buffer, "%.0f", 100.0 * static_cast<double>(n) / static_cast<double>(count));
        return std::to_string(n) + "（" + buffer + "%）";
    };
    std::string summary;
    if (!total) summary = "まだ記録がありません。受信機を更新後に録音された通話から集計します。";
    else {
        std::string parts;
        for (int k = 0; k < 4; ++k) parts += std::string(k ? "・" : "") + kSyncLabels[k] + " " + share(overall[kSyncKinds[k]], total);
        summary = "録音 " + std::to_string(total) + " 件: " + parts + "\n通話の途中にも同期バーストがあった録音 " + std::to_string(mid_calls) + " 件（うちCSM取得 " + std::to_string(mid_csm) + " 件）";
    }
    std::vector<std::size_t> order(by_frequency.size());
    for (std::size_t i = 0; i < order.size(); ++i) order[i] = i;
    auto count_of = [&](std::size_t i) { std::int64_t n = 0; for (const auto& [k, v] : by_frequency[i].second) n += v; return n; };
    std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) { return count_of(a) > count_of(b); });
    json rows = json::array();
    for (std::size_t index : order) {
        const auto& [frequency, counter] = by_frequency[index];
        const std::int64_t count = count_of(index);
        json cells = json::array(), shares = json::array();
        for (const char* kind : kSyncKinds) {
            const auto it = counter.find(kind);
            const std::int64_t n = it == counter.end() ? 0 : it->second;
            cells.push_back(share(n, count));
            shares.push_back(static_cast<double>(n) / static_cast<double>(count));
        }
        const auto label = std::find_if(plan_labels_.begin(), plan_labels_.end(), [&](const auto& p) { return p.first == frequency; });
        char mhz[32];
        std::snprintf(mhz, sizeof mhz, "%.5f", static_cast<double>(frequency) / 1e6);
        rows.push_back({{"label", label == plan_labels_.end() ? "—" : label->second}, {"frequency", mhz}, {"count", count}, {"cells", cells}, {"shares", shares}});
    }
    json kinds = json::array();
    for (const char* label : kSyncLabels) kinds.push_back(label);
    return {{"summary", summary}, {"rows", rows}, {"kinds", kinds}};
}

// ----------------------------------------------------------------------------------------------------- レポート
void UsageSession::report_open(const nlohmann::json& request) {
    const auto open = request.find("open");
    if (open != request.end() && !(open->is_boolean() && open->get<bool>()) && !(open->is_number() && open->get<double>() != 0) &&
        !(open->is_string() && !open->get_ref<const std::string&>().empty())) {
        report_.reset();
        return;
    }
    std::string preset = "直近7日";
    const auto given = request.find("preset");
    if (given != request.end()) {
        if (!given->is_string()) throw UsageError("Invalid report period");
        preset = given->get<std::string>();
    }
    if (!one_of_presets(preset)) throw UsageError("Invalid report period");
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    const long long today = days_from_civil(local.tm_year + 1900, local.tm_mon + 1, local.tm_mday);
    long long first = today, last = today;
    if (preset == "昨日") first = last = today - 1;
    else if (preset == "直近7日") first = today - 6;
    else if (preset == "今月") first = days_from_civil(local.tm_year + 1900, local.tm_mon + 1, 1);
    else if (preset == "先月") {
        const long long month_start = days_from_civil(local.tm_year + 1900, local.tm_mon + 1, 1);
        last = month_start - 1;
        int y, m, d;
        civil_from_days(last, y, m, d);
        first = days_from_civil(y, m, 1);
    } else if (preset == "期間を指定") {
        long long days[2];
        const char* keys[2] = {"first", "last"};
        for (int k = 0; k < 2; ++k) {
            const auto it = request.find(keys[k]);
            const std::string text = it != request.end() && it->is_string() ? it->get<std::string>() : std::string();
            int y = 0, m = 0, d = 0;
            if (text.size() != 10 || text[4] != '-' || text[7] != '-' || sscanf_s(text.c_str(), "%4d-%2d-%2d", &y, &m, &d) != 3 || !valid_day(y, m, d))
                throw UsageError("日付は YYYY-MM-DD で指定してください。");
            days[k] = days_from_civil(y, m, d);
        }
        first = days[0];
        last = days[1];
    }
    if (first > last) std::swap(first, last);
    Report report;
    report.preset = preset;
    civil_from_days(first, report.first.year, report.first.month, report.first.day);
    civil_from_days(last, report.last.year, report.last.month, report.last.day);
    report_ = report;
}

json UsageSession::report_status() {
    const Report& r = *report_;
    const double since = local_midnight(r.first.year, r.first.month, r.first.day);
    const double until = local_midnight(r.last.year, r.last.month, r.last.day) + 86400;
    std::vector<std::string> rule_items, alias_items;
    for (const auto& rule : usage.monitor.rules) { rule_items.push_back(rule.csm); rule_items.push_back(rule.note); }
    for (const auto& [csm, alias] : usage.aliases) { alias_items.push_back(csm); alias_items.push_back(alias); }
    auto pointers = [](const std::vector<std::string>& items) {
        std::vector<const char*> out;
        for (const auto& s : items) out.push_back(s.c_str());
        return out;
    };
    const auto rules = pointers(rule_items), aliases = pointers(alias_items);
    const std::string log_dir = usage.log_dir();
    UsageReport* handle = ur_build(log_dir.c_str(), since, until, rules.empty() ? nullptr : rules.data(), static_cast<int>(usage.monitor.rules.size()),
                                   aliases.empty() ? nullptr : aliases.data(), static_cast<int>(usage.aliases.size()));
    if (!handle) throw std::bad_alloc();
    char* summary = ur_summary(handle);
    const std::string summary_text = summary ? summary : "";
    ur_free_text(summary);
    ur_free(handle);
    std::string stamp = period_text(since, until);
    for (auto at = stamp.find(" ～ "); at != std::string::npos; at = stamp.find(" ～ ")) stamp.replace(at, std::string(" ～ ").size(), "_");
    return {{"preset", r.preset}, {"first", iso_text(r.first.year, r.first.month, r.first.day)}, {"last", iso_text(r.last.year, r.last.month, r.last.day)},
            {"summary", summary_text}, {"folder", log_dir}, {"name", "usage_report_" + stamp}};
}

void UsageSession::report_export(const nlohmann::json& request) {
    const auto path = request.find("path"), format = request.find("format");
    if (!report_ || path == request.end() || !path->is_string() || format == request.end() || !format->is_string()) throw UsageError("Invalid report request");
    const std::string text = path->get<std::string>(), kind = format->get<std::string>();
    if (text.find_first_not_of(" \t\r\n\v\f") == std::string::npos || (kind != "html" && kind != "csv")) throw UsageError("Invalid report request");
    fs::path target = P(text);
    std::string suffix = target.extension().string();
    for (auto& c : suffix) c = static_cast<char>(c >= 'A' && c <= 'Z' ? c + 32 : c);
    if (suffix != "." + kind) target = target.parent_path() / (target.filename().string() + "." + kind);
    target.make_preferred();
    std::error_code ec;
    if (!target.parent_path().empty()) fs::create_directories(target.parent_path(), ec);
    const Report& r = *report_;
    const double since = local_midnight(r.first.year, r.first.month, r.first.day);
    const double until = local_midnight(r.last.year, r.last.month, r.last.day) + 86400;
    std::vector<std::string> rule_items, alias_items;
    for (const auto& rule : usage.monitor.rules) { rule_items.push_back(rule.csm); rule_items.push_back(rule.note); }
    for (const auto& [csm, alias] : usage.aliases) { alias_items.push_back(csm); alias_items.push_back(alias); }
    std::vector<const char*> rules, aliases;
    for (const auto& s : rule_items) rules.push_back(s.c_str());
    for (const auto& s : alias_items) aliases.push_back(s.c_str());
    const std::string log_dir = usage.log_dir();
    UsageReport* handle = ur_build(log_dir.c_str(), since, until, rules.empty() ? nullptr : rules.data(), static_cast<int>(usage.monitor.rules.size()),
                                   aliases.empty() ? nullptr : aliases.data(), static_cast<int>(usage.aliases.size()));
    if (!handle) throw std::bad_alloc();
    const std::string out = U(target);
    const int failed = kind == "html" ? ur_write_html(handle, out.c_str(), static_cast<double>(std::time(nullptr))) : ur_write_csv(handle, out.c_str());
    ur_free(handle);
    if (failed) throw UsageError("書き出せませんでした: cannot write " + out);
    message = "レポートを書き出しました: " + out;
    if (kind == "html" && open_file) open_file(out);   // the printable report opens in the browser, as the Qt dialog does
}

bool UsageSession::one_of_presets(const std::string& value) {
    for (const char* p : kPresets) if (value == p) return true;
    return false;
}

// ------------------------------------------------------------------------------------------------ 録音を再生
std::string UsageSession::find_recording(const std::string& data_dir, const CallRecord& call) {
    if (call.data || !call.frequency_hz || *call.frequency_hz == 0.0) return {};
    const std::int64_t frequency = static_cast<std::int64_t>(std::nearbyint(*call.frequency_hz));
    const double first = call.started - kRecordingMatchSec, last = std::max(call.last_open, call.started) + kRecordingMatchSec;
    std::set<std::string> days = {local_text(first, "%Y-%m-%d"), local_text(last, "%Y-%m-%d")};
    const std::string needle = "_" + std::to_string(frequency) + "_";
    std::string best;
    double best_distance = 0.0;
    for (const auto& day : days) {
        const fs::path folder = P(data_dir) / "raw" / day;
        std::error_code ec;
        if (!fs::is_directory(folder, ec)) continue;
        for (fs::directory_iterator it(folder, ec), end; !ec && it != end; it.increment(ec)) {
            const std::string name = it->path().filename().string();
            const std::string suffix = ".t98raw";
            if (name.size() < suffix.size() || name.compare(name.size() - suffix.size(), suffix.size(), suffix) != 0) continue;
            const auto at = name.find(needle);
            if (at == std::string::npos || at + needle.size() + suffix.size() > name.size()) continue;
            std::tm stamp{};
            int microseconds = 0;
            if (name.size() < 22 || name[8] != '_' || sscanf_s(name.c_str(), "%4d%2d%2d_%2d%2d%2d", &stamp.tm_year, &stamp.tm_mon, &stamp.tm_mday, &stamp.tm_hour, &stamp.tm_min, &stamp.tm_sec) != 6) continue;
            bool digits = name[15] == '_';
            for (int k = 16; k < 22; ++k) digits = digits && name[static_cast<std::size_t>(k)] >= '0' && name[static_cast<std::size_t>(k)] <= '9';
            if (!digits) continue;
            microseconds = std::atoi(name.substr(16, 6).c_str());
            stamp.tm_year -= 1900;
            stamp.tm_mon -= 1;
            stamp.tm_isdst = -1;
            const double started = static_cast<double>(std::mktime(&stamp)) + microseconds / 1e6;
            if (first <= started && started <= last) {
                const double distance = std::fabs(started - call.started);
                if (best.empty() || distance < best_distance) { best_distance = distance; best = U(it->path()); }
            }
        }
    }
    return best;
}

}  // namespace t98
