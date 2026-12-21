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
#include "gain_compare.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <set>
#include <sstream>

#include "frame.hpp"
#include "u8fs.hpp"

extern "C" {
#include "call_log.h"
}

namespace t98 {
namespace gain_compare {

const char* const kDefaultCandidates = "自動, 20, 30, 40, 49";
const char* const kIntro = "受信を続けたまま、ゲイン設定を順に切り替えて、設定ごとの受信の良さ（受信レベル・欠落率・CRC）を比べます。"
                           "交信の多い時間帯に、合計30分〜1時間ほど実行してください。この窓を閉じても続け、終わると元の設定に戻します。";
const char* const kCandidatesTip = "「自動」（SDRのAGC）と、手動ゲインの dB 値をカンマ区切りで。\nRTL-SDR は近い段階（0〜49.6 dB）に合わせます。";
const char* const kDwellTip = "1つの設定を続ける時間です。切り替え直後の10秒は数えません。";
const char* const kRoundsTip = "候補を何周するかです。時間帯による交信の偏りを均すため、2周以上をおすすめします。";
const char* const kTableTip = "欠落率: 交信中に受信できなかったフレームの割合（小さいほど良い）。\n"
                              "同じ局での欠落率の差: 複数の設定で受信できた局について、1つ目の設定との差の中央値（マイナスなら1つ目より良い）。局の強さの違いに左右されにくい値です。";
const char* const kHeaders[9] = {"設定", "交信", "受信レベル\n中央値", "欠落率\n中央値", "欠落率\n平均", "CRC\n平均", "10dB未満", "雑音フロア", "同じ局での\n欠落率の差"};

namespace {

namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

std::string fmt(const char* format, double value) {
    char buffer[96];
    std::snprintf(buffer, sizeof buffer, format, value);
    return buffer;
}

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

std::string replace_all(std::string s, const std::string& from, const std::string& to) {
    for (std::size_t at = s.find(from); at != std::string::npos; at = s.find(from, at + to.size())) s.replace(at, from.size(), to);
    return s;
}

// float(text): the whole text (white space around) must be a number
std::optional<double> parse_float(const std::string& text) {
    const std::string s = strip(text);
    if (s.empty()) return std::nullopt;
    char* end = nullptr;
    const double v = std::strtod(s.c_str(), &end);
    if (end == s.c_str() || *end != 0) return std::nullopt;
    return v;
}

double round_half_even(double v) { return std::nearbyint(v); }

std::string local_text(double when, const char* format) {
    std::time_t moment = static_cast<std::time_t>(std::floor(when));
    std::tm local{};
    localtime_s(&local, &moment);
    char buffer[64];
    std::strftime(buffer, sizeof buffer, format, &local);
    return buffer;
}

double median_of(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    const std::size_t n = values.size();
    return n % 2 ? values[n / 2] : (values[n / 2 - 1] + values[n / 2]) / 2;
}

// statistics.mean: the exact sum (here a compensated double-double sum), divided by n
double mean_of(const std::vector<double>& values) {
    double sum = 0, carry = 0;
    for (double v : values) {
        const double t = sum + v;
        carry += std::fabs(sum) >= std::fabs(v) ? (sum - t) + v : (v - t) + sum;
        sum = t;
    }
    return (sum + carry) / static_cast<double>(values.size());
}

std::optional<double> median_opt(const std::vector<std::optional<double>>& values) {
    std::vector<double> kept;
    for (const auto& v : values) if (v) kept.push_back(*v);
    return kept.empty() ? std::nullopt : std::optional<double>(median_of(kept));
}

std::optional<double> mean_opt(const std::vector<std::optional<double>>& values) {
    std::vector<double> kept;
    for (const auto& v : values) if (v) kept.push_back(*v);
    return kept.empty() ? std::nullopt : std::optional<double>(mean_of(kept));
}

// csv.reader over a file's text (quoted fields may hold separators and line breaks)
std::vector<std::vector<std::string>> read_csv(const fs::path& path, bool& ok) {
    std::ifstream in(path, std::ios::binary);
    ok = static_cast<bool>(in);
    std::vector<std::vector<std::string>> rows;
    if (!ok) return rows;
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);
    std::vector<std::string> row;
    std::string field;
    bool quoted = false, any = false;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char c = text[i];
        if (quoted) {
            if (c == '"') { if (i + 1 < text.size() && text[i + 1] == '"') { field += '"'; ++i; } else quoted = false; }
            else field += c;
        } else if (c == '"') { quoted = true; any = true; }
        else if (c == ',') { row.push_back(field); field.clear(); any = true; }
        else if (c == '\r' || c == '\n') {
            if (c == '\r' && i + 1 < text.size() && text[i + 1] == '\n') ++i;
            if (any || !field.empty()) { row.push_back(field); rows.push_back(row); }
            else rows.push_back({});   // a blank line is an empty row
            row.clear();
            field.clear();
            any = false;
        } else { field += c; any = true; }
    }
    if (any || !field.empty()) { row.push_back(field); rows.push_back(row); }
    return rows;
}

struct UsageRow { double started, seconds; std::optional<std::int64_t> hz; std::string csm; std::optional<double> level, crc; };

std::optional<double> float_cell(const std::vector<std::string>& row, std::size_t index) {
    if (index >= row.size()) return std::nullopt;
    return parse_float(row[index]);
}

std::vector<UsageRow> usage_calls(const fs::path& log_dir, double since, double until) {
    std::vector<UsageRow> rows;
    double day = since - 86400;
    while (day <= until + 86400) {
        const fs::path path = log_dir / ("usage_" + local_text(day, "%Y-%m-%d") + ".csv");
        day += 86400;
        bool ok = false;
        const auto table = read_csv(path, ok);
        if (!ok) continue;
        for (std::size_t r = 1; r < table.size(); ++r) {
            const auto& row = table[r];
            if (row.size() < 11) continue;
            double started;
            if (!cl_parse_stamp(row[0].c_str(), &started)) continue;
            const auto seconds = parse_float(row[1]);
            if (!seconds) continue;
            std::optional<std::int64_t> hz;
            if (!row[3].empty()) {
                const auto mhz = parse_float(row[3]);
                if (!mhz) continue;
                hz = static_cast<std::int64_t>(round_half_even(*mhz * 1e6));
            }
            if (since <= started && started <= until) rows.push_back({started, *seconds, hz, row[4], float_cell(row, 12), float_cell(row, 13)});
        }
    }
    return rows;
}

struct EduCount { double started; int frames, missed; };

// {(start wall, Hz): (frames, missed)} for recordings that started in [since - 3, until + 3]
std::map<std::int64_t, std::vector<EduCount>> edu_files(const fs::path& edu_dir, double since, double until) {
    std::map<std::pair<double, std::int64_t>, std::pair<int, int>> found;
    std::set<std::string> days = {local_text(since, "%Y-%m-%d"), local_text(until, "%Y-%m-%d")};
    for (const auto& day : days) {
        std::vector<fs::path> paths;
        std::error_code ec;
        for (fs::directory_iterator it(edu_dir / day, ec), end; !ec && it != end; it.increment(ec))
            if (it->path().extension() == ".jsonl") paths.push_back(it->path());
        std::sort(paths.begin(), paths.end());
        for (const auto& path : paths) {
            const std::string name = path.filename().string();
            std::vector<std::string> parts;
            std::size_t start = 0;
            while (true) {
                const auto at = name.find('_', start);
                parts.push_back(name.substr(start, at == std::string::npos ? std::string::npos : at - start));
                if (at == std::string::npos) break;
                start = at + 1;
            }
            std::tm stamp{};
            if (name.size() < 15 || name[8] != '_' || parts.size() < 5) continue;
            bool digits = true;
            for (int i = 0; i < 15; ++i) if (i != 8 && !std::isdigit(static_cast<unsigned char>(name[static_cast<std::size_t>(i)]))) digits = false;
            if (!digits) continue;
            auto num = [&](int at, int n) { return std::atoi(name.substr(static_cast<std::size_t>(at), static_cast<std::size_t>(n)).c_str()); };
            stamp.tm_year = num(0, 4) - 1900; stamp.tm_mon = num(4, 2) - 1; stamp.tm_mday = num(6, 2);
            stamp.tm_hour = num(9, 2); stamp.tm_min = num(11, 2); stamp.tm_sec = num(13, 2);
            stamp.tm_isdst = -1;
            const auto hz_text = strip(parts[4]);
            if (hz_text.empty() || !std::all_of(hz_text.begin(), hz_text.end(), [](unsigned char c) { return std::isdigit(c); })) continue;
            const double started = static_cast<double>(std::mktime(&stamp));
            const std::int64_t hz = std::stoll(hz_text);
            if (!(since - MatchSec <= started && started <= until + MatchSec)) continue;
            int frames = 0, missed = 0;
            std::ifstream in(path, std::ios::binary);
            if (!in) continue;
            std::string line;
            while (std::getline(in, line)) {
                const nlohmann::json entry = nlohmann::json::parse(line, nullptr, false);
                if (!entry.is_object()) continue;
                const auto type = entry.find("type");
                if (type == entry.end() || !type->is_string() || *type != "frame") continue;
                ++frames;
                const auto m = entry.find("missed");
                if (m != entry.end() && m->is_number()) missed += static_cast<int>(m->get<double>());
                else if (m != entry.end() && m->is_boolean()) missed += m->get<bool>() ? 1 : 0;
            }
            found[{started, hz}] = {frames, missed};
        }
    }
    std::map<std::int64_t, std::vector<EduCount>> by_hz;
    for (const auto& [key, counts] : found) by_hz[key.second].push_back({key.first, counts.first, counts.second});
    return by_hz;
}

struct CallQuality { double started; std::string csm; std::optional<double> level, crc; int frames, missed; double loss() const { return frames + missed ? static_cast<double>(missed) / (frames + missed) : 0.0; } };

std::vector<std::pair<std::string, std::vector<CallQuality>>> collect_calls(const std::string& data_dir, const std::vector<Window>& windows) {
    std::vector<std::pair<std::string, std::vector<CallQuality>>> by_setting;
    if (windows.empty()) return by_setting;
    double since = windows[0].start, until = windows[0].end;
    for (const auto& w : windows) { since = std::min(since, w.start); until = std::max(until, w.end); }
    const fs::path root = P(data_dir);
    const auto usage = usage_calls(root / "monitor", since, until);
    const auto edu = edu_files(root / "edu", since, until);
    for (const auto& row : usage) {
        if (row.csm.empty() || !row.hz) continue;
        const Window* window = nullptr;
        for (const auto& w : windows) if (w.start <= row.started && row.started + row.seconds <= w.end) { window = &w; break; }
        if (!window) continue;
        const EduCount* match = nullptr;
        for (std::int64_t h : {*row.hz - 1, *row.hz, *row.hz + 1}) {
            const auto it = edu.find(h);
            if (it == edu.end()) continue;
            for (const auto& c : it->second) if (std::fabs(c.started - row.started) <= MatchSec) { match = &c; break; }
            if (match) break;
        }
        if (!match || match->frames < MinFrames) continue;
        const std::string label = window->setting.label();
        auto at = std::find_if(by_setting.begin(), by_setting.end(), [&](const auto& p) { return p.first == label; });
        if (at == by_setting.end()) { by_setting.emplace_back(label, std::vector<CallQuality>()); at = by_setting.end() - 1; }
        at->second.push_back({row.started, row.csm, row.level, row.crc, match->frames, match->missed});
    }
    return by_setting;
}

std::string csv_field(const std::string& f) {
    if (f.find_first_of(",\"\r\n") == std::string::npos) return f;
    std::string out = "\"";
    for (char c : f) { if (c == '"') out += '"'; out += c; }
    return out + "\"";
}

std::string csv_row(const std::vector<std::string>& fields) {
    std::string out;
    for (std::size_t i = 0; i < fields.size(); ++i) out += (i ? "," : "") + csv_field(fields[i]);
    return out + "\r\n";   // a row without fields is an empty line
}

std::string opt_fmt(const std::optional<double>& v, double scale = 1.0) { return v ? fmt("%.1f", *v * scale) : std::string(); }

}  // namespace

// ------------------------------------------------------------------------------------------------------- settings
std::string GainSetting::label() const {
    if (automatic) return "自動（AGC）";
    return "手動 " + fmt("%g", gain_db) + " dB";
}

GainSetting GainSetting::parse(const std::string& original) {
    const std::string text = strip(original);
    const std::string low = lower(text);
    if (low == "auto" || low == "agc" || text.compare(0, std::string("自動").size(), "自動") == 0) return {true, 0.0};
    const auto value = parse_float(replace_all(text, "dB", ""));
    if (!value) throw std::invalid_argument("could not convert string to float");
    return {false, *value};
}

std::vector<GainSetting> parse_settings(const std::string& text) {
    std::vector<GainSetting> settings;
    const std::string normalized = replace_all(text, "、", ",");
    std::size_t start = 0;
    while (true) {
        const auto comma = normalized.find(',', start);
        const std::string part = normalized.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
        if (!strip(part).empty()) {
            const GainSetting setting = GainSetting::parse(part);
            if (std::find(settings.begin(), settings.end(), setting) == settings.end()) settings.push_back(setting);
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return settings;
}

std::string total_text(const std::string& text, int dwell_min, int rounds) {
    try {
        const auto count = static_cast<int>(parse_settings(text).size());
        return std::to_string(count) + " 設定 × " + std::to_string(dwell_min) + " 分 × " + std::to_string(rounds) + " 周 = 約 " + std::to_string(count * dwell_min * rounds) + " 分";
    } catch (const std::invalid_argument&) {
        return "設定の書き方が正しくありません（例: 自動, 20, 30, 40）";
    }
}

std::vector<GainSetting> check_start(const std::string& text) {
    std::vector<GainSetting> settings;
    try { settings = parse_settings(text); }
    catch (const std::invalid_argument&) { throw std::invalid_argument("比べる設定は「自動」か dB の数値をカンマ区切りで入れてください。"); }
    if (settings.size() < 2) throw std::invalid_argument("比べる設定を2つ以上入れてください。");
    return settings;
}

// ---------------------------------------------------------------------------------------------------------------- Run
Run::Run(const std::vector<GainSetting>& settings, double dwell_sec, int rounds) {
    for (int r = 0; r < rounds; ++r) for (const auto& s : settings) steps.emplace_back(s, dwell_sec);
}

double Run::remaining(double now) const {
    if (finished() || !step_until) return 0.0;
    double rest = 0.0;
    for (std::size_t i = static_cast<std::size_t>(index + 1); i < steps.size(); ++i) rest += steps[i].second;
    return std::max(0.0, *step_until - now) + rest;
}

std::optional<GainSetting> Run::tick(double now, double wall, std::optional<double> floor_db) {
    if (finished()) return std::nullopt;
    if (!step_until || now >= *step_until) {
        if (!windows.empty()) windows.back().end = wall;
        ++index;
        if (finished()) return std::nullopt;
        const auto& [setting, dwell] = steps[static_cast<std::size_t>(index)];
        step_until = now + dwell;
        if (!started_wall) started_wall = wall;
        windows.push_back({setting, wall + SettleSec, wall + dwell, {}});
        return setting;
    }
    if (floor_db && now - floor_at >= FloorSampleSec && !windows.empty() && wall >= windows.back().start) {
        floor_at = now;
        windows.back().floors.push_back(*floor_db);
    }
    return std::nullopt;
}

void Run::stop(double wall) {
    if (!windows.empty() && !finished()) windows.back().end = wall;
    index = static_cast<int>(steps.size());
}

// ------------------------------------------------------------------------------------------------------- analysis
std::vector<SettingResult> analyze(const std::string& data_dir, const std::vector<Window>& windows) {
    const auto calls = collect_calls(data_dir, windows);
    std::vector<std::string> labels;
    for (const auto& w : windows) { const std::string l = w.setting.label(); if (std::find(labels.begin(), labels.end(), l) == labels.end()) labels.push_back(l); }
    auto group_of = [&](const std::string& label) -> const std::vector<CallQuality>* {
        for (const auto& [l, group] : calls) if (l == label) return &group;
        return nullptr;
    };
    std::vector<SettingResult> results;
    for (const auto& label : labels) {
        std::vector<std::optional<double>> floors;
        for (const auto& w : windows) if (w.setting.label() == label) for (double f : w.floors) floors.push_back(f);
        const auto* group = group_of(label);
        std::vector<std::optional<double>> levels, losses, crcs;
        std::vector<double> present_levels;
        if (group) for (const auto& c : *group) {
            levels.push_back(c.level);
            losses.push_back(c.loss());
            crcs.push_back(c.crc);
            if (c.level) present_levels.push_back(*c.level);
        }
        SettingResult r;
        r.label = label;
        r.calls = group ? static_cast<int>(group->size()) : 0;
        r.level_db = median_opt(levels);
        r.loss_median = median_opt(losses);
        r.loss_mean = mean_opt(losses);
        r.crc_mean = mean_opt(crcs);
        if (!present_levels.empty()) r.weak_share = static_cast<double>(std::count_if(present_levels.begin(), present_levels.end(), [](double v) { return v < WeakDb; })) / static_cast<double>(present_levels.size());
        r.floor_dbfs = mean_opt(floors);
        results.push_back(r);
    }
    if (!results.empty()) {
        const std::string base = labels[0];
        std::map<std::string, std::map<std::string, std::vector<double>>> per_station;
        for (const auto& [label, group] : calls) for (const auto& c : group) per_station[c.csm][label].push_back(c.loss());
        for (std::size_t i = 1; i < results.size(); ++i) {
            std::vector<double> diffs;
            for (const auto& [csm, by] : per_station) {
                const auto a = by.find(results[i].label), b = by.find(base);
                if (a != by.end() && b != by.end()) diffs.push_back(median_of(a->second) - median_of(b->second));
            }
            results[i].paired_csms = static_cast<int>(diffs.size());
            if (!diffs.empty()) results[i].paired_loss_diff = median_of(diffs);
        }
    }
    return results;
}

std::string save_results(const std::string& folder, const std::vector<Window>& windows, const std::vector<SettingResult>& results) {
    std::error_code ec;
    fs::create_directories(P(folder), ec);
    const fs::path path = P(folder) / ("gain_compare_" + local_text(static_cast<double>(std::time(nullptr)), "%Y%m%d_%H%M%S") + ".csv");
    std::string text = "\xEF\xBB\xBF";
    text += csv_row({"設定", "交信", "受信レベル中央値(dB)", "欠落率中央値(%)", "欠落率平均(%)", "CRC平均(%)", "10dB未満の割合(%)", "雑音フロア(dBFS)", "同じ局の数", "同じ局での欠落率の差(ポイント)"});
    for (const auto& r : results)
        text += csv_row({r.label, std::to_string(r.calls), opt_fmt(r.level_db), opt_fmt(r.loss_median, 100), opt_fmt(r.loss_mean, 100), opt_fmt(r.crc_mean), opt_fmt(r.weak_share, 100),
                         opt_fmt(r.floor_dbfs), std::to_string(r.paired_csms), opt_fmt(r.paired_loss_diff, 100)});
    text += "\r\n";
    text += csv_row({"区間", "設定", "開始", "終了"});
    for (const auto& w : windows) text += csv_row({"", w.setting.label(), local_text(w.start, "%H:%M:%S"), local_text(w.end, "%H:%M:%S")});
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) return {};
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    return out ? U(path) : std::string();
}

// ------------------------------------------------------------------------------------------------------- texts
std::string progress_text(const Run& run, double now) {
    return std::to_string(run.index + 1) + "/" + std::to_string(run.steps.size()) + ": " + run.current()->label() + "（残り 約" + fmt("%.0f", run.remaining(now) / 60) + " 分）";
}

std::optional<int> best_index(const std::vector<SettingResult>& results) {
    std::optional<std::pair<double, int>> best;
    for (std::size_t i = 0; i < results.size(); ++i)
        if (results[i].loss_median && results[i].calls >= MinCalls && (!best || std::make_pair(*results[i].loss_median, static_cast<int>(i)) < *best)) best = std::make_pair(*results[i].loss_median, static_cast<int>(i));
    return best ? std::optional<int>(best->second) : std::nullopt;
}

std::vector<std::vector<std::string>> result_rows(const std::vector<SettingResult>& results) {
    auto pct = [](const std::optional<double>& v) { return v ? fmt("%.1f", *v * 100) + "%" : std::string("—"); };
    auto num = [](const std::optional<double>& v, const char* unit) { return v ? fmt("%.1f", *v) + unit : std::string("—"); };
    std::vector<std::vector<std::string>> rows;
    for (std::size_t row = 0; row < results.size(); ++row) {
        const auto& r = results[row];
        std::string paired = "—";
        if (row == 0) paired = "基準";
        else if (r.paired_loss_diff) {
            char buffer[64];
            std::snprintf(buffer, sizeof buffer, "%+.1f", *r.paired_loss_diff * 100);
            paired = std::string(buffer) + " pt（" + std::to_string(r.paired_csms) + "局）";
        }
        rows.push_back({r.label, std::to_string(r.calls), num(r.level_db, " dB"), pct(r.loss_median), pct(r.loss_mean), num(r.crc_mean, "%"), pct(r.weak_share), num(r.floor_dbfs, " dBFS"), paired});
    }
    return rows;
}

std::string summary_text(const std::string& message, const std::vector<SettingResult>& results, const std::string& path) {
    std::string text = path.empty() ? message : message + " 結果: " + path;
    if (const auto best = best_index(results)) text += "\n欠落率がいちばん小さかったのは「" + results[static_cast<std::size_t>(*best)].label + "」です（緑の行）。";
    std::string few;
    for (const auto& r : results) if (r.calls < MinCalls) few += (few.empty() ? "" : ", ") + r.label;
    if (!few.empty()) text += "\n交信が5件未満の設定（" + few + "）は参考程度です。交信の多い時間帯にもう一度試してください。";
    return text;
}

std::optional<double> spectrum_floor_db(const nlohmann::json& state) {
    if (!state.is_object() || state.empty()) return std::nullopt;
    std::vector<float> db;
    double center = 0, rate = 0;
    if (!decode_spectrum(state, db, center, rate) || db.empty()) return std::nullopt;
    std::sort(db.begin(), db.end());
    const std::size_t n = db.size();
    const float median = n % 2 ? db[n / 2] : static_cast<float>((db[n / 2 - 1] + db[n / 2]) / 2.0f);
    return static_cast<double>(median);
}

}  // namespace gain_compare
}  // namespace t98
