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
#include "watchers.hpp"

#include <algorithm>
#include <cstring>

namespace t98 {
namespace {

using json = nlohmann::json;

// call_notifier._tokens: the text with 、 ， and spaces turned into commas, split, stripped
std::vector<std::string> tokens(std::string text) {
    auto replace_all = [&](const std::string& from, const std::string& to) {
        for (auto at = text.find(from); at != std::string::npos; at = text.find(from, at + to.size())) text.replace(at, from.size(), to);
    };
    replace_all("、", ",");
    replace_all("，", ",");
    replace_all(" ", ",");
    std::vector<std::string> out;
    std::size_t start = 0;
    while (true) {
        const auto comma = text.find(',', start);
        std::string token = text.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
        const auto b = token.find_first_not_of(" \t\r\n\v\f");
        if (b != std::string::npos) out.push_back(token.substr(b, token.find_last_not_of(" \t\r\n\v\f") - b + 1));
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return out;
}

// ','.join(map(str, values.get(key, [])))
std::string joined(const nlohmann::ordered_json& values, const char* key) {
    const auto it = values.find(key);
    if (it == values.end()) return {};
    std::vector<std::string> items;
    auto text_of = [](const nlohmann::ordered_json& v) {
        if (v.is_string()) return v.get<std::string>();
        if (v.is_boolean()) return std::string(v.get<bool>() ? "True" : "False");
        if (v.is_null()) return std::string("None");
        return v.dump();
    };
    if (it->is_array()) for (const auto& v : *it) items.push_back(text_of(v));
    else if (it->is_string()) {   // iterating a string yields its characters
        const std::string s = it->get<std::string>();
        for (std::size_t i = 0; i < s.size();) {
            std::size_t n = 1;
            const unsigned char c = static_cast<unsigned char>(s[i]);
            if (c >= 0xF0) n = 4; else if (c >= 0xE0) n = 3; else if (c >= 0xC0) n = 2;
            items.push_back(s.substr(i, n));
            i += n;
        }
    } else return {};
    std::string out;
    for (std::size_t i = 0; i < items.size(); ++i) out += (i ? "," : "") + items[i];
    return out;
}

// audio_options._int_value
std::int64_t int_value(const nlohmann::ordered_json& values, const char* key, std::int64_t fallback) {
    const auto it = values.find(key);
    return it != values.end() && it->is_number_integer() ? it->get<std::int64_t>() : fallback;
}

std::string two_digits(int n) { char b[16]; std::snprintf(b, sizeof b, "%02d", n); return b; }

}  // namespace

std::vector<std::string> parse_csm_list(const std::string& text) {
    auto items = tokens(text);
    std::sort(items.begin(), items.end());
    items.erase(std::unique(items.begin(), items.end()), items.end());
    return items;
}

std::vector<std::int64_t> parse_user_codes(const std::string& text) {
    std::vector<std::int64_t> codes;
    for (const auto& token : tokens(text))
        if (std::all_of(token.begin(), token.end(), [](unsigned char c) { return c >= '0' && c <= '9'; }) && token.size() < 18) codes.push_back(std::stoll(token));
    std::sort(codes.begin(), codes.end());
    codes.erase(std::unique(codes.begin(), codes.end()), codes.end());
    return codes;
}

std::vector<WlView> notifier_views(const std::map<int, ChannelView>& channels, const std::vector<std::pair<int, std::int64_t>>& slot_frequency) {
    auto frequency_of = [&](int slot) -> std::optional<std::int64_t> {
        for (const auto& [s, f] : slot_frequency) if (s == slot) return f;
        return std::nullopt;
    };
    std::vector<WlView> views;
    for (const auto& [id, view] : channels) {
        WlView v;
        std::memset(&v, 0, sizeof v);
        v.channel_id = id;
        v.open = view.rx_status.is_string() && view.rx_status == "OPEN";
        if (const auto f = frequency_of(id)) { v.has_freq = 1; v.freq_hz = *f; }
        if (view.csm.is_string() && !view.csm.get_ref<const std::string&>().empty()) {
            v.has_csm = 1;
            std::snprintf(v.csm, sizeof v.csm, "%s", view.csm.get<std::string>().c_str());
        }
        if (view.sacch.is_object()) {
            const auto code = view.sacch.find("UserCode");
            if (code != view.sacch.end() && code->is_number_integer()) { v.has_uc = 1; v.user_code = code->get<std::int64_t>(); }
            const auto stat = view.sacch.find("CallStat");
            v.call_stat_secret = stat != view.sacch.end() && stat->is_number() && stat->get<double>() == 1.0;
        }
        v.audio_key_wait = view.audio_status.is_string() && (view.audio_status == "Key required" || view.audio_status == "Replaying from start");
        views.push_back(v);
    }
    return views;
}

CallWatch::CallWatch() : handle_(wl_notifier_new()) {}
CallWatch::~CallWatch() { wl_notifier_free(handle_); }

std::vector<Notice> CallWatch::update(const std::map<int, ChannelView>& channels, const nlohmann::ordered_json& values, const std::set<std::int64_t>& notify_frequencies,
                                      const std::vector<std::pair<int, std::int64_t>>& slot_frequency, const std::map<int, std::string>& labels, double now) {
    std::vector<Notice> notices;
    const auto csms = parse_csm_list(joined(values, "notify_csms"));
    const auto codes = parse_user_codes(joined(values, "notify_user_codes"));
    if (notify_frequencies.empty() && csms.empty() && codes.empty()) return notices;   // no rules: nothing to watch
    if (channels.empty()) return notices;
    auto frequency_of = [&](int slot) -> std::optional<std::int64_t> {
        for (const auto& [s, f] : slot_frequency) if (s == slot) return f;
        return std::nullopt;
    };
    const std::vector<WlView> views = notifier_views(channels, slot_frequency);
    std::vector<std::int64_t> frequencies(notify_frequencies.begin(), notify_frequencies.end());
    std::vector<const char*> csm_pointers;
    for (const auto& c : csms) csm_pointers.push_back(c.c_str());
    const std::int64_t cooldown = int_value(values, "notify_cooldown_seconds", 60);
    std::vector<WlNotice> out(64);
    const int written = wl_notifier_update(handle_, views.data(), static_cast<int>(views.size()), frequencies.data(), static_cast<int>(frequencies.size()), codes.data(),
                                           static_cast<int>(codes.size()), csm_pointers.data(), static_cast<int>(csm_pointers.size()), now, static_cast<double>(cooldown),
                                           out.data(), 64);
    for (int i = 0; i < written; ++i) {
        const WlNotice& n = out[static_cast<std::size_t>(i)];
        std::vector<std::string> parts, reasons;
        if (n.reasons & 1) reasons.push_back("周波数");
        if (n.reasons & 2) reasons.push_back("CSM");
        if (n.reasons & 4) reasons.push_back("ユーザーコード");
        if (n.has_csm) parts.push_back(std::string("CSM ") + n.csm);
        if (n.has_uc) parts.push_back("UC " + std::to_string(n.user_code));
        parts.push_back(n.encrypted ? "秘話" : "平文 / 未判定");
        std::string why;
        for (std::size_t k = 0; k < reasons.size(); ++k) why += (k ? " / " : "") + reasons[k];
        parts.push_back("一致: " + why);
        std::string body;
        for (std::size_t k = 0; k < parts.size(); ++k) body += (k ? "  ·  " : "") + parts[k];
        Notice notice;
        const auto label = labels.find(n.channel_id);
        std::string title = label != labels.end() ? label->second : "CH " + two_digits(n.channel_id);
        if (const auto f = frequency_of(n.channel_id)) {
            char mhz[48];
            std::snprintf(mhz, sizeof mhz, "  %.5f MHz", static_cast<double>(*f) / 1e6);
            title += mhz;
        }
        notice.title = "通話開始  " + title;
        notice.body = body;
        notice.slot = n.channel_id;
        if ((n.reasons & 2) && n.has_csm) notice.entries.push_back(std::string("csm:") + n.csm);
        if ((n.reasons & 4) && n.has_uc) notice.entries.push_back("code:" + std::to_string(n.user_code));
        notices.push_back(std::move(notice));
    }
    return notices;
}

std::vector<Notice> HealthWatch::update(double now, const nlohmann::ordered_json& values, bool backend_stalled, const json& freq_error, bool active) {
    const auto stall_it = values.find("health_stall");
    const bool stall = !(stall_it != values.end() && stall_it->is_boolean() && !stall_it->get<bool>());   // values.get('health_stall', True) is not False
    const int freq_hz = static_cast<int>(int_value(values, "health_freq_hz", 300)), quiet = static_cast<int>(int_value(values, "health_quiet_minutes", 0));
    int has_error = 0, channels = 0;
    double estimate = 0.0;
    if (freq_error.is_object() && freq_error.contains("estimate_hz") && freq_error["estimate_hz"].is_number()) {
        const auto count = freq_error.find("channels");
        channels = count == freq_error.end() ? 0 : count->is_number() ? static_cast<int>(count->get<double>()) : 0;
        estimate = freq_error["estimate_hz"].get<double>();
        has_error = 1;
    }
    int keys[8];
    char titles[8][96], bodies[8][256];
    const int count = wl_health_update(&state_, now, stall, freq_hz, quiet, backend_stalled, has_error, channels, estimate, active, keys, titles, bodies, 8);
    std::vector<Notice> notices;
    for (int i = 0; i < count; ++i) {
        Notice n;
        n.title = titles[i];
        n.body = bodies[i];
        n.category = "health";
        notices.push_back(std::move(n));
    }
    return notices;
}

}  // namespace t98
