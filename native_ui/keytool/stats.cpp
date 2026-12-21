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
#include "stats.hpp"

#include <algorithm>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <set>
#include <stdexcept>

#include "list_rows.hpp"
#include "recording_files.hpp"
#include "tables.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

using nlohmann::ordered_json;

namespace {

std::string read_all(const std::string& path, bool* ok = nullptr) {
    std::ifstream in(P(path), std::ios::binary);
    if (ok) *ok = static_cast<bool>(in);
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

// datetime.strptime(base[:15], "%Y%m%d_%H%M%S").timestamp(): local time
std::optional<long long> started_of(const std::string& base) {
    if (base.size() < 15 || base[8] != '_') return std::nullopt;
    for (int i = 0; i < 15; ++i) if (i != 8 && (base[static_cast<std::size_t>(i)] < '0' || base[static_cast<std::size_t>(i)] > '9')) return std::nullopt;
    const auto num = [&](int at, int n) { return std::stoi(base.substr(static_cast<std::size_t>(at), static_cast<std::size_t>(n))); };
    std::tm t{};
    t.tm_year = num(0, 4) - 1900; t.tm_mon = num(4, 2) - 1; t.tm_mday = num(6, 2); t.tm_hour = num(9, 2); t.tm_min = num(11, 2); t.tm_sec = num(13, 2);
    if (t.tm_mon < 0 || t.tm_mon > 11 || t.tm_mday < 1 || t.tm_mday > 31 || t.tm_hour > 23 || t.tm_min > 59 || t.tm_sec > 59) return std::nullopt;
    t.tm_isdst = -1;
    const std::time_t value = std::mktime(&t);
    if (value == static_cast<std::time_t>(-1)) return std::nullopt;
    return static_cast<long long>(value);
}

struct EduCounts { long long frames = 0, ok = 0; long long uc = -1; };

EduCounts read_edu(const std::string& path, bool* readable) {
    EduCounts out;
    const std::string data = read_all(path, readable);
    static const std::string frame = "\"type\": \"frame\"";
    for (std::size_t at = data.find(frame); at != std::string::npos; at = data.find(frame, at + frame.size())) ++out.frames;
    // "crcOK": true, "userCode": (\d+)   -- Counter.most_common(1): the most frequent code, the first seen on a tie
    static const std::string marker = "\"crcOK\": true, \"userCode\": ";
    std::map<std::string, long long> counts;
    std::vector<std::string> order;
    for (std::size_t at = data.find(marker); at != std::string::npos; at = data.find(marker, at + marker.size())) {
        std::size_t end = at + marker.size();
        while (end < data.size() && data[end] >= '0' && data[end] <= '9') ++end;
        if (end == at + marker.size()) continue;
        const std::string code = data.substr(at + marker.size(), end - at - marker.size());
        if (!counts.count(code)) order.push_back(code);
        ++counts[code];
        ++out.ok;
    }
    long long best = 0;
    for (const auto& code : order) if (counts[code] > best) { best = counts[code]; out.uc = std::stoll(code); }
    return out;
}

}  // namespace

ordered_json compute_stats(const std::string& data_dir, const std::string& cache_path_in, const std::function<void(int, int)>& progress) {
    const Layout layout = layout_for(data_dir);
    const std::string cache_path = cache_path_in.empty() ? (std::filesystem::path(P(data_dir)) / "stats_cache.json").u8string() : cache_path_in;
    ordered_json cache = ordered_json::object();
    try {
        bool ok = false;
        const std::string text = read_all(cache_path, &ok);
        if (ok) { auto parsed = ordered_json::parse(text); if (parsed.is_object()) cache = std::move(parsed); }
    } catch (const std::exception&) {}
    const ManualKeys keys = load_manual_keys_full(data_dir);
    const auto files = list_files(layout.raw, ".t98raw");
    std::set<std::string> seen;
    std::vector<std::vector<long long>> edu_rows;
    ordered_json sessions = ordered_json::array(), edu = ordered_json::array();
    int index = 0;
    for (const auto& file : files) {
        ++index;
        const std::string base = recording_base(file.path);
        seen.insert(base);
        if (progress && index % 500 == 0) progress(index, static_cast<int>(files.size()));
        const auto started = started_of(base);
        if (!started) continue;
        const std::string edu_file = edu_path(layout, base);
        long long edu_size = -1;
        if (!edu_file.empty()) {
            std::error_code ec;
            const auto size = std::filesystem::file_size(std::filesystem::path(P(edu_file)), ec);
            if (ec) { edu_size = -1; } else edu_size = static_cast<long long>(size);
        }
        const auto found = cache.find(base);
        const bool fresh = found != cache.end() && found->is_array() && found->size() == 8 && (*found)[0].is_number() && (*found)[1].is_number()
                           && (*found)[0].get<double>() == static_cast<double>(file.size) && (*found)[1].get<double>() == static_cast<double>(edu_size);
        if (!fresh) {
            const HeaderInfo header = read_header_info(file.path);
            EduCounts counts;
            if (!edu_file.empty() && edu_size >= 0) { bool readable = false; counts = read_edu(edu_file, &readable); }
            cache[base] = ordered_json::array({file.size, edu_size, header.freq_hz ? (header.freq_hz ? *header.freq_hz : 0) : 0, header.csm ? *header.csm : std::string(),
                                               header.secret ? ordered_json(*header.secret) : ordered_json(), counts.frames, counts.ok, counts.uc});
        }
        const ordered_json& entry = cache[base];
        long long freq = entry[2].get<long long>();
        const std::string csm = entry[3].get<std::string>();
        const long long frames = entry[5].get<long long>(), ok = entry[6].get<long long>(), uc = entry[7].get<long long>();
        if (const auto named = name_frequency(file.path); named && *named) freq = *named;
        std::string code;
        if (entry[4].is_boolean() && !entry[4].get<bool>()) code = "Off";
        else if (entry[4].is_boolean()) {
            const bool known = (!csm.empty() && keys.by_csm.count(csm)) || (uc >= 0 && keys.by_user.count(uc)) || keys.by_freq.count(freq);
            code = known ? "KeyApplied" : "SuspectedOn";
        } else code = "Unknown";
        const double duration = raw_duration_from_size(file.size).value_or(0.0);
        if (!freq) continue;
        sessions.push_back({*started, std::round(duration * 10.0) / 10.0, freq, csm, code, uc});
        if (frames) edu.push_back({*started, freq, frames, ok});
    }
    for (auto it = cache.begin(); it != cache.end();) it = seen.count(it.key()) ? std::next(it) : cache.erase(it);   // deleted recordings leave the cache
    try {
        std::ofstream out(P(cache_path), std::ios::binary | std::ios::trunc);
        out << cache.dump(-1, ' ', false);
    } catch (const std::exception&) {}
    if (sessions.empty()) throw std::runtime_error("集計できる交信がありません（録音がありません）");
    std::stable_sort(sessions.begin(), sessions.end(), [](const ordered_json& a, const ordered_json& b) { return a[0].get<long long>() < b[0].get<long long>(); });
    long long first = sessions.front()[0].get<long long>(), last = first;
    for (const auto& s : sessions) { first = std::min(first, s[0].get<long long>()); last = std::max(last, s[0].get<long long>()); }
    const std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char stamp[32];
    std::strftime(stamp, sizeof stamp, "%Y-%m-%d %H:%M", &local);
    ordered_json aliases = ordered_json::object();
    for (const auto& [k, v] : load_user_alias(data_dir)) aliases[std::to_string(k)] = v;
    ordered_json meta = {{"generated", stamp}, {"span_start_ts", first}, {"span_end_ts", last}, {"n_sessions", sessions.size()}, {"n_edu", edu.size()}, {"user_alias", aliases}};
    return {{"meta", meta}, {"sessions", sessions}, {"edu", edu}};
}

bool render_dashboard(const ordered_json& stats, const std::string& template_path, const std::string& chartjs_src, const std::string& out_path, std::string* error) {
    bool ok = false;
    std::string html = read_all(template_path, &ok);
    if (!ok) { if (error) *error = "統計テンプレートがありません: " + template_path; return false; }
    const auto replace = [&](const std::string& what, const std::string& with) { const auto at = html.find(what); if (at != std::string::npos) html.replace(at, what.size(), with); };
    // json.dumps(stats, ensure_ascii=False, default=str): the data goes into a script, so a "</" is not allowed to close it
    replace("__STATS_JSON__", stats.dump(-1, ' ', false));
    replace("__CHARTJS__", chartjs_src);
    std::ofstream out(P(out_path), std::ios::binary | std::ios::trunc);
    if (!out) { if (error) *error = "書き込めません: " + out_path; return false; }
    out << html;
    return true;
}

}  // namespace keytool
}  // namespace t98
