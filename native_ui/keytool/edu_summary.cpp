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
#include "edu_summary.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iterator>
#include <vector>

#include "recording_files.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

namespace {

// Python's utf-8 decoder: overlong forms, surrogates and values above U+10FFFF are errors
bool valid_utf8(const std::string& s) {
    const auto* p = reinterpret_cast<const unsigned char*>(s.data());
    const std::size_t n = s.size();
    for (std::size_t i = 0; i < n;) {
        const unsigned char c = p[i];
        if (c < 0x80) { ++i; continue; }
        std::size_t len;
        unsigned lowest, value;
        if (c >= 0xC2 && c <= 0xDF) { len = 2; lowest = 0x80; value = c & 0x1F; }
        else if (c >= 0xE0 && c <= 0xEF) { len = 3; lowest = 0x800; value = c & 0x0F; }
        else if (c >= 0xF0 && c <= 0xF4) { len = 4; lowest = 0x10000; value = c & 0x07; }
        else return false;
        if (i + len > n) return false;
        for (std::size_t k = 1; k < len; ++k) { if ((p[i + k] & 0xC0) != 0x80) return false; value = (value << 6) | (p[i + k] & 0x3F); }
        if (value < lowest || value > 0x10FFFF || (value >= 0xD800 && value <= 0xDFFF)) return false;
        i += len;
    }
    return true;
}

// Python truthiness of a JSON value
bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}

// value == n in Python (a bool and a float compare with an int)
bool eq(const json& v, long long n) {
    if (v.is_boolean()) return static_cast<long long>(v.get<bool>()) == n;
    if (v.is_number()) return v.get<double>() == static_cast<double>(n);
    return false;
}
// type(value) is int (bool excluded)
bool is_int(const json& v) { return v.is_number_integer(); }

const json* field(const json& object, const char* key) { const auto it = object.find(key); return it == object.end() ? nullptr : &*it; }

struct Counter {   // collections.Counter over small ints: insertion order decides ties of most_common(1)
    std::vector<std::pair<long long, long long>> items;
    void add(long long key) { for (auto& e : items) if (e.first == key) { ++e.second; return; } items.emplace_back(key, 1); }
    bool empty() const { return items.empty(); }
    long long get(long long key) const { for (const auto& e : items) if (e.first == key) return e.second; return 0; }
    long long total() const { long long t = 0; for (const auto& e : items) t += e.second; return t; }
    long long most_common() const { const auto* best = &items.front(); for (const auto& e : items) if (e.second > best->second) best = &e; return best->first; }
};

std::vector<std::string> universal_lines(const std::string& text) {   // text-mode iteration: \n, \r\n and \r end a line
    std::vector<std::string> lines;
    std::string current;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char c = text[i];
        if (c == '\n' || c == '\r') { if (c == '\r' && i + 1 < text.size() && text[i + 1] == '\n') ++i; lines.push_back(current); current.clear(); }
        else current.push_back(c);
    }
    if (!current.empty()) lines.push_back(current);
    return lines;
}

bool blank(const std::string& s) { return std::all_of(s.begin(), s.end(), [](unsigned char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v' || c == 0x1c || c == 0x1d || c == 0x1e || c == 0x1f; }); }

std::optional<bool> ralcwi_privacy(const json& row, const json& sacch, const json& rich) {   // ralcwi_recording.privacy_control
    const json* type = field(row, "type");
    const json* frame = field(row, "F");
    const json* codec = field(row, "codec");
    const json* parity = field(rich, "parityOK");
    const json* mode = field(rich, "M");
    const json* crc = field(sacch, "crcOK");
    const json* msg = field(sacch, "msgType");
    const json* stat = field(sacch, "callStat");
    const json* user = field(sacch, "userCode");
    const json* maker = field(sacch, "makerCode");
    if (!(type && type->is_string() && type->get<std::string>() == "frame") || !(frame && eq(*frame, 1)) || !(codec && codec->is_string() && codec->get<std::string>() == "ralcwi")) return std::nullopt;
    if (!(parity && parity->is_boolean() && parity->get<bool>()) || !(mode && eq(*mode, 3)) || !(crc && crc->is_boolean() && crc->get<bool>())) return std::nullopt;
    if (!(msg && eq(*msg, 10)) || !(stat && eq(*stat, 0)) || !(user && eq(*user, 0))) return std::nullopt;
    if (maker && eq(*maker, 101)) return true;
    if (maker && eq(*maker, 117)) return false;
    return std::nullopt;
}

}  // namespace

json EduSummary::to_json() const {
    auto opt = [](const std::optional<long long>& v) { return v ? json(*v) : json(nullptr); };
    json out = json::object();
    out["tot"] = tot; out["okc"] = okc; out["okp"] = okp; out["voice"] = voice; out["traffic"] = traffic;
    out["uc"] = opt(uc); out["mk"] = opt(mk);
    out["sec"] = sec ? json(*sec) : json(nullptr);
    out["ext"] = ext;
    out["rsec"] = rsec ? json(*rsec) : json(nullptr);
    out["crc_pct"] = crc_pct ? json(*crc_pct) : json(nullptr);
    out["bursts"] = bursts; out["lost"] = lost; out["max_missed"] = max_missed; out["missed_unknown"] = missed_unknown; out["malformed"] = malformed;
    return out;
}

std::optional<EduSummary> summarize_text(const std::string& text) {
    if (!valid_utf8(text)) return std::nullopt;
    std::vector<json> rows;
    long long malformed = 0;
    for (const auto& line : universal_lines(text)) {
        if (blank(line)) continue;
        json row = json::parse(line, nullptr, false);
        if (row.is_discarded()) { ++malformed; continue; }
        if (!row.is_object()) { ++malformed; continue; }
        const json* kind = field(row, "type");
        if (kind && kind->is_string() && kind->get<std::string>() == "header") continue;
        rows.push_back(std::move(row));
    }
    EduSummary s;
    s.malformed = malformed;
    Counter users, makers, states, ralcwi_states;
    long long enhanced = 0;
    const json empty = json::object();
    for (const auto& row : rows) {
        const json* sacch_field = field(row, "sacch");
        const json* rich_field = field(row, "rich");
        const json& sacch = sacch_field && truthy(*sacch_field) ? *sacch_field : empty;   // `row.get("sacch") or {}`
        const json& rich = rich_field && truthy(*rich_field) ? *rich_field : empty;
        if (!sacch.is_object() || !rich.is_object()) return std::nullopt;                  // .get on a non-dict: AttributeError -> None
        if (const auto state = ralcwi_privacy(row, sacch, rich)) ralcwi_states.add(*state ? 1 : 0);
        ++s.tot;
        const json* crc_field = field(sacch, "crcOK");
        const json* parity_field = field(rich, "parityOK");
        const bool crc = crc_field && truthy(*crc_field), parity = parity_field && truthy(*parity_field);
        s.okc += crc;
        s.okp += parity;
        const json* frame = field(row, "F");
        if (frame && eq(*frame, 1)) {
            const json* missed_field = field(row, "missed");
            const bool known = missed_field && is_int(*missed_field) && missed_field->get<long long>() >= 0;
            s.missed_unknown += !known;
            if (s.bursts && known) { s.lost += missed_field->get<long long>(); s.max_missed = std::max(s.max_missed, missed_field->get<long long>()); }
            ++s.bursts;
            if (parity) {
                ++s.traffic;
                const json* mode = field(rich, "M");
                if (mode && (eq(*mode, 1) || eq(*mode, 2) || eq(*mode, 3))) ++s.voice;
                const json* msg = field(sacch, "msgType");
                if (crc && (!msg || eq(*msg, 0) || eq(*msg, 1) || eq(*msg, 2))) {
                    const json* stat = field(sacch, "callStat");
                    if (stat && (eq(*stat, 0) || eq(*stat, 1))) {
                        const long long value = eq(*stat, 1) ? 1 : 0;
                        states.add(value);
                        if (msg && eq(*msg, 2) && value == 1) ++enhanced;
                    }
                    const json* user = field(sacch, "userCode");
                    if (user && is_int(*user) && user->get<long long>() >= 0) users.add(user->get<long long>());
                    const json* maker = field(sacch, "makerCode");
                    if (maker && is_int(*maker) && maker->get<long long>() >= 0) makers.add(maker->get<long long>());
                }
            }
        }
    }
    if (!users.empty()) s.uc = users.most_common();
    if (!makers.empty()) s.mk = makers.most_common();
    if (!states.empty()) { s.sec = states.get(1) > states.get(0); s.ext = states.get(1) > states.get(0) && 2 * enhanced > states.get(1); }
    if (ralcwi_states.items.size() == 1 && ralcwi_states.total() >= 2) s.rsec = ralcwi_states.items.front().first == 1;
    if (s.tot) s.crc_pct = 100.0 * static_cast<double>(s.okc) / static_cast<double>(s.tot);
    return s;
}

std::optional<EduSummary> parse_summary(const std::string& path) {
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return std::nullopt;
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);   // utf-8-sig
    return summarize_text(text);
}

std::pair<std::optional<double>, std::optional<long long>> gap_values(const std::optional<EduSummary>& summary, std::optional<long long> expected_frames) {
    if (!summary || !summary->bursts) return {};
    if (summary->missed_unknown || summary->malformed) return {};
    if (expected_frames && summary->bursts != *expected_frames) return {};
    return {100.0 * static_cast<double>(summary->lost) / static_cast<double>(summary->bursts + summary->lost), 80 * summary->max_missed};
}

}  // namespace keytool
}  // namespace t98
