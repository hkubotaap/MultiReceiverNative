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
#include "patrol.hpp"

#include <algorithm>
#include <cmath>
#include <cctype>

namespace t98 {
namespace {

using json = nlohmann::json;

// type(default)(value) for an int setting read from a preference (text, or whatever a memory preference holds)
long long setting_int(const json& value, long long fallback) {
    if (value.is_boolean()) return value.get<bool>() ? 1 : 0;
    if (value.is_number_integer()) return value.get<long long>();
    if (value.is_number_float()) {
        const double d = value.get<double>();
        return std::isfinite(d) && std::fabs(d) < 9e18 ? static_cast<long long>(d) : fallback;   // int(float) truncates
    }
    if (value.is_string()) {
        std::string s = value.get<std::string>();
        const auto b = s.find_first_not_of(" \t\r\n\v\f");
        if (b == std::string::npos) return fallback;
        s = s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
        std::size_t i = 0;
        bool negative = false;
        if (s[i] == '+' || s[i] == '-') { negative = s[i] == '-'; ++i; }
        if (i >= s.size()) return fallback;
        long long n = 0;
        bool digit_before = false;
        for (; i < s.size(); ++i) {
            if (s[i] == '_' && digit_before && i + 1 < s.size() && std::isdigit(static_cast<unsigned char>(s[i + 1]))) { digit_before = false; continue; }
            if (!std::isdigit(static_cast<unsigned char>(s[i]))) return fallback;
            digit_before = true;
            if (n > 900000000000000000LL) return fallback;
            n = n * 10 + (s[i] - '0');
        }
        return negative ? -n : n;
    }
    return fallback;
}

bool setting_bool(const json& value) {
    std::string t = python_str(value);
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}

}  // namespace

PatrolSettings load_patrol(const Preferences& preferences, const std::vector<Band>& bands) {
    PatrolSettings s;
    std::set<std::string> chosen;
    const std::string text = python_str(preferences.get("patrol/bands", ""));
    std::size_t start = 0;
    while (true) {
        const auto comma = text.find(',', start);
        const std::string key = text.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
        if (!key.empty()) chosen.insert(key);
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    for (const auto& band : bands) if (chosen.count(band.key)) s.bands.push_back(band.key);
    s.dwell_sec = setting_int(preferences.get("patrol/dwell_sec", 30), 30);
    s.hold = setting_bool(preferences.get("patrol/hold", true));
    s.hang_sec = setting_int(preferences.get("patrol/hang_sec", 5), 5);
    s.max_stay_sec = setting_int(preferences.get("patrol/max_stay_sec", 300), 300);
    return s;
}

std::string check_patrol(const PatrolSettings& s) {
    if (s.bands.size() < 2) return "巡回する帯域を2つ以上選んでください。";
    const struct { long long value, low, high; } ranges[] = {{s.dwell_sec, 10, 3600}, {s.hang_sec, 1, 120}, {s.max_stay_sec, 0, 3600}};
    for (const auto& r : ranges) if (r.value < r.low || r.value > r.high) return "巡回の時間が範囲外です。";
    return {};
}

void save_patrol(Preferences& preferences, const PatrolSettings& s) {
    std::string joined;
    for (std::size_t i = 0; i < s.bands.size(); ++i) joined += (i ? "," : "") + s.bands[i];
    preferences.set("patrol/bands", joined);
    preferences.set("patrol/dwell_sec", s.dwell_sec);
    preferences.set("patrol/hold", s.hold);
    preferences.set("patrol/hang_sec", s.hang_sec);
    preferences.set("patrol/max_stay_sec", s.max_stay_sec);
}

nlohmann::ordered_json patrol_status(const Preferences& preferences, const std::vector<Band>& bands) {
    const PatrolSettings s = load_patrol(preferences, bands);
    nlohmann::ordered_json all = nlohmann::ordered_json::array();
    for (const auto& band : bands) all.push_back(nlohmann::ordered_json::array({band.key, band.name}));
    return {{"bands", s.bands}, {"dwell_sec", s.dwell_sec}, {"hold", s.hold}, {"hang_sec", s.hang_sec}, {"max_stay_sec", s.max_stay_sec}, {"all_bands", all},
            {"dwell_range", nlohmann::ordered_json::array({10, 3600})}, {"hang_range", nlohmann::ordered_json::array({1, 120})},
            {"max_stay_range", nlohmann::ordered_json::array({0, 3600})},
            {"note", "受信を止めずに切り替えられる帯域だけを巡回します。SDRの設定が違って再起動が必要な帯域は、巡回中は飛ばします。録音は帯域が変わるところで区切ります。巡回は操作パネルの「巡回」でオン・オフします。"}};
}

bool BandPatrol::due(double now, const PatrolSettings& s, bool active) {
    return wl_patrol_due(&state_, now, static_cast<int>(s.dwell_sec), s.hold, static_cast<int>(s.hang_sec), static_cast<int>(s.max_stay_sec), active) != 0;
}

std::string BandPatrol::next_band(const std::string& current, const PatrolSettings& s) const {
    std::vector<std::string> bands;
    for (const auto& b : s.bands) if (!skipped.count(b)) bands.push_back(b);
    if (bands.empty() || (bands.size() == 1 && bands[0] == current)) return {};
    const auto at = std::find(bands.begin(), bands.end(), current);
    if (!current.empty() && at != bands.end()) return bands[static_cast<std::size_t>(at - bands.begin() + 1) % bands.size()];
    return bands[0];
}

}  // namespace t98
