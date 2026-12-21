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
#include "reception_levels.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <regex>
#include <set>

#include "recording_files.hpp"
#include "tables.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;

namespace {

constexpr double kMatchSeconds = 3.0, kStatIntervalSeconds = 2.0;

bool is_digit(char c) { return c >= '0' && c <= '9'; }
bool all_digits(const std::string& s, std::size_t from, std::size_t count) { for (std::size_t i = from; i < from + count; ++i) if (i >= s.size() || !is_digit(s[i])) return false; return true; }

// time.mktime((y, m, d, hh, mm, ss, 0, 0, -1)) in the local zone
bool local_epoch(int year, int month, int day, int hour, int minute, int second, double& out) {
    std::tm tm{};
    tm.tm_year = year - 1900; tm.tm_mon = month - 1; tm.tm_mday = day; tm.tm_hour = hour; tm.tm_min = minute; tm.tm_sec = second; tm.tm_isdst = -1;
    const std::time_t t = std::mktime(&tm);
    if (t == static_cast<std::time_t>(-1)) return false;
    out = static_cast<double>(t);
    return true;
}

bool parse_clock(const std::string& text, double& out) {   // "YYYY-MM-DD HH:MM:SS"
    if (text.size() != 19 || text[4] != '-' || text[7] != '-' || text[10] != ' ' || text[13] != ':' || text[16] != ':') return false;
    if (!all_digits(text, 0, 4) || !all_digits(text, 5, 2) || !all_digits(text, 8, 2) || !all_digits(text, 11, 2) || !all_digits(text, 14, 2) || !all_digits(text, 17, 2)) return false;
    const int hour = std::stoi(text.substr(11, 2)), minute = std::stoi(text.substr(14, 2)), second = std::stoi(text.substr(17, 2));
    if (hour > 23 || minute > 59 || second > 61) return false;
    return local_epoch(std::stoi(text.substr(0, 4)), std::stoi(text.substr(5, 2)), std::stoi(text.substr(8, 2)), hour, minute, second, out);
}

bool parse_float(const std::string& raw, double& out) {   // float(text): surrounding whitespace allowed, no hex
    std::size_t a = 0, b = raw.size();
    while (a < b && (raw[a] == ' ' || raw[a] == '\t' || raw[a] == '\n' || raw[a] == '\r' || raw[a] == '\f' || raw[a] == '\v')) ++a;
    while (b > a && (raw[b - 1] == ' ' || raw[b - 1] == '\t' || raw[b - 1] == '\n' || raw[b - 1] == '\r' || raw[b - 1] == '\f' || raw[b - 1] == '\v')) --b;
    const std::string text = raw.substr(a, b - a);
    if (text.empty() || text.find_first_of("xX") != std::string::npos) return false;
    char* end = nullptr;
    out = std::strtod(text.c_str(), &end);
    return end == text.c_str() + text.size();
}

std::string day_text(double epoch) {
    const std::time_t t = static_cast<std::time_t>(std::floor(epoch));
    std::tm tm{};
    localtime_s(&tm, &t);
    char buffer[16];
    std::strftime(buffer, sizeof buffer, "%Y-%m-%d", &tm);
    return buffer;
}

}  // namespace

std::optional<std::pair<double, long long>> recording_key(const std::string& path) {
    const std::string name = file_name(path);
    // (\d{8})_(\d{6})_(\d{6})_ch\d+_(\d{6,10})_  searched anywhere in the name
    for (std::size_t i = 0; i + 26 <= name.size(); ++i) {
        if (!all_digits(name, i, 8) || name[i + 8] != '_' || !all_digits(name, i + 9, 6) || name[i + 15] != '_' || !all_digits(name, i + 16, 6) || name[i + 22] != '_' || name[i + 23] != 'c' || name[i + 24] != 'h') continue;
        std::size_t p = i + 25, digits = 0;
        while (p + digits < name.size() && is_digit(name[p + digits])) ++digits;
        if (digits == 0 || p + digits >= name.size()) continue;
        // \d+ then _ then \d{6,10} then _: try the split points of the channel number
        for (std::size_t channel = digits; channel >= 1; --channel) {
            if (name[p + channel] != '_') continue;
            std::size_t q = p + channel + 1, count = 0;
            while (q + count < name.size() && is_digit(name[q + count])) ++count;
            for (std::size_t use = std::min<std::size_t>(count, 10); use >= 6; --use) {
                if (q + use < name.size() && name[q + use] == '_') {
                    const std::string day = name.substr(i, 8), clock = name.substr(i + 9, 6), micro = name.substr(i + 16, 6);
                    double base = 0;
                    if (!local_epoch(std::stoi(day.substr(0, 4)), std::stoi(day.substr(4, 2)), std::stoi(day.substr(6, 2)), std::stoi(clock.substr(0, 2)), std::stoi(clock.substr(2, 2)), std::stoi(clock.substr(4, 2)), base)) return std::nullopt;
                    return std::make_pair(base + std::stod(micro) / 1e6, std::stoll(name.substr(q, use)));
                }
                if (use == 6) break;
            }
        }
    }
    return std::nullopt;
}

CallsByFrequency parse_usage_log(const std::string& path) {
    CallsByFrequency calls;
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return calls;
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);
    const auto rows = csv_rows(text);
    if (rows.empty()) return calls;
    const auto& header = rows[0];
    const auto level_it = std::find(header.begin(), header.end(), std::string("受信レベル(dB)"));
    if (header.empty() || level_it == header.end()) return calls;
    const std::size_t level_at = static_cast<std::size_t>(level_it - header.begin());
    for (std::size_t r = 1; r < rows.size(); ++r) {
        const auto& row = rows[r];
        if (row.size() <= 3 || row.size() <= level_at) { if (row.empty()) continue; if (row.size() < 4 || row.size() <= level_at) continue; }
        double started = 0, seconds = 0, megahertz = 0, level = 0;
        if (!parse_clock(row[0], started) || !parse_float(row[1], seconds) || !parse_float(row[3], megahertz) || !parse_float(row[level_at], level)) continue;
        if (!std::isfinite(megahertz)) continue;
        const long long hz = static_cast<long long>(std::nearbyint(megahertz * 1e6));
        calls[hz].push_back({started, started + std::max(0.0, seconds), level});
    }
    for (auto& [hz, entries] : calls) std::stable_sort(entries.begin(), entries.end(), [](const Call& a, const Call& b) { return a.start != b.start ? a.start < b.start : a.end != b.end ? a.end < b.end : a.level < b.level; });
    return calls;
}

ReceptionLevels::ReceptionLevels(const std::string& data_dir) : monitor_dir_((fs::path(P(data_dir)) / "monitor").u8string()) {}

void ReceptionLevels::refresh() { std::lock_guard<std::mutex> g(lock_); checked_.clear(); }

const CallsByFrequency& ReceptionLevels::calls(const std::string& day) {
    static const CallsByFrequency none;
    const auto now = std::chrono::steady_clock::now();
    {
        std::lock_guard<std::mutex> g(lock_);
        const auto it = days_.find(day);
        const auto seen = checked_.find(day);
        if (it != days_.end() && it->second.present && seen != checked_.end() && std::chrono::duration<double>(now - seen->second).count() < kStatIntervalSeconds) return it->second.calls;
    }
    const std::string path = (fs::path(P(monitor_dir_)) / ("usage_" + day + ".csv")).u8string();
    std::error_code ec;
    const auto size = fs::file_size(P(path), ec);
    if (ec) { std::lock_guard<std::mutex> g(lock_); days_.erase(day); return none; }
    const auto time = fs::last_write_time(P(path), ec);
    const long long mtime = static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count());
    {
        std::lock_guard<std::mutex> g(lock_);
        auto it = days_.find(day);
        if (it != days_.end() && it->second.present && it->second.size == static_cast<long long>(size) && it->second.mtime_ns == mtime) { checked_[day] = now; return it->second.calls; }
    }
    CallsByFrequency parsed = parse_usage_log(path);
    std::lock_guard<std::mutex> g(lock_);
    Day& entry = days_[day];
    entry.size = static_cast<long long>(size); entry.mtime_ns = mtime; entry.calls = std::move(parsed); entry.present = true;
    checked_[day] = now;
    return entry.calls;
}

std::optional<double> ReceptionLevels::level_db(const std::string& path) {
    const auto key = recording_key(path);
    if (!key) return std::nullopt;
    const double started = key->first;
    const long long hz = key->second;
    std::optional<std::pair<double, double>> best;   // (distance, level)
    const std::set<std::string> days{day_text(started), day_text(started - kMatchSeconds - 600)};   // a call across midnight is in the day before
    for (const auto& day : days) {
        const auto& by_hz = calls(day);
        const auto found = by_hz.find(hz);
        if (found == by_hz.end() || found->second.empty()) continue;
        const auto& entries = found->second;
        // bisect_right(entries, (started + 3, inf, inf))
        const auto index = static_cast<std::size_t>(std::upper_bound(entries.begin(), entries.end(), started + kMatchSeconds, [](double v, const Call& c) { return v < c.start; }) - entries.begin());
        const std::size_t lowest = index > 50 ? index - 50 : 0;
        for (std::size_t i = index; i > lowest; --i) {
            const Call& call = entries[i - 1];
            if (call.start - kMatchSeconds <= started && started <= call.end + kMatchSeconds) {
                const double distance = std::fabs(started - call.start);
                if (!best || distance < best->first) best = std::make_pair(distance, call.level);
            } else if (call.end + kMatchSeconds < started - 600) break;
        }
    }
    return best ? std::optional<double>(best->second) : std::nullopt;
}

}  // namespace keytool
}  // namespace t98
