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
#include "call_csm.hpp"

#include <cmath>
#include <cstdio>

namespace t98 {
namespace keytool {

using nlohmann::ordered_json;

namespace {

bool is_int(const ordered_json& v) { return v.is_number_integer() && !v.is_boolean(); }

bool reliable(const ordered_json& e, int max_errors) {
    if (!e.is_object()) return false;
    const auto csm = e.find("csm");
    if (csm == e.end() || !csm->is_string() || csm->get<std::string>().empty()) return false;
    const auto crc = e.find("crcOK");
    if (crc != e.end() && crc->is_boolean() && !crc->get<bool>()) return false;
    const auto errors = e.find("errors");
    if (errors == e.end() || errors->is_null()) return true;
    return is_int(*errors) && errors->get<long long>() <= max_errors;
}

// `e.get('errors') or 0`
long long errors_of(const ordered_json& e) {
    const auto errors = e.find("errors");
    if (errors == e.end() || errors->is_null()) return 0;
    if (errors->is_boolean()) return errors->get<bool>() ? 1 : 0;
    return errors->is_number() ? static_cast<long long>(errors->get<double>()) : 0;
}

bool end_mark(const ordered_json& row) {
    if (!row.is_object()) return false;
    const auto rich = row.find("rich");
    if (rich == row.end() || !rich->is_object()) return false;
    const auto m = rich->find("M");
    return m != rich->end() && m->is_number() && m->get<double>() == 5;
}

std::string one_decimal(double v) { char t[32]; std::snprintf(t, sizeof t, "%.1f", v); return t; }

}  // namespace

std::vector<CsmSegment> csm_segments(const std::vector<ordered_json>& rows, int max_errors) {
    std::vector<std::pair<int, std::string>> changes;
    for (std::size_t index = 0; index < rows.size(); ++index) {
        const auto& row = rows[index];
        if (!row.is_object()) continue;
        const auto sync = row.find("sync");
        if (sync == row.end() || !sync->is_array()) continue;
        const ordered_json* best = nullptr;
        for (const auto& e : *sync) {
            if (!reliable(e, max_errors) || errors_of(e) > max_errors) continue;
            if (!best || errors_of(e) < errors_of(*best)) best = &e;   // ties: the first one read
        }
        if (!best) continue;
        const std::string csm = (*best)["csm"].get<std::string>();
        if (changes.empty() || changes.back().second != csm) changes.push_back({static_cast<int>(index), csm});
    }
    std::vector<CsmSegment> segments;
    for (std::size_t n = 0; n < changes.size(); ++n) {
        const int end = n + 1 < changes.size() ? changes[n + 1].first : static_cast<int>(rows.size());
        segments.push_back({changes[n].second, n == 0 ? 0 : changes[n].first, end});
    }
    return segments;
}

std::vector<std::string> distinct_stations(const std::vector<CsmSegment>& segments) {
    std::vector<std::string> seen;
    for (const auto& s : segments) {
        bool known = false;
        for (const auto& t : seen) known = known || t == s.csm;
        if (!known) seen.push_back(s.csm);
    }
    return seen;
}

std::string describe_csm(const std::vector<CsmSegment>& segments, const std::map<std::string, std::string>& aliases, double spf) {
    if (distinct_stations(segments).size() < 2) return "";
    std::string text = "CSM切替: ";
    for (std::size_t i = 0; i < segments.size(); ++i) {
        const auto& s = segments[i];
        const auto name = aliases.find(s.csm);
        const bool named = name != aliases.end() && !name->second.empty();
        if (i) text += " → ";
        text += (named ? s.csm + "（" + name->second + "）" : s.csm) + " " + one_decimal(s.start * spf) + "〜" + one_decimal(s.end * spf) + "秒";
    }
    return text;
}

std::vector<int> suspected_switches(const std::vector<ordered_json>& rows, const std::vector<CsmSegment>& segments, int tolerance) {
    std::vector<int> found;
    std::size_t index = 0;
    while (index < rows.size()) {
        if (end_mark(rows[index])) {
            while (index < rows.size() && end_mark(rows[index])) ++index;
            if (index < rows.size()) found.push_back(static_cast<int>(index));   // a run reaching the end is the recording's own end
        } else {
            ++index;
        }
    }
    std::vector<int> out;
    for (int frame : found) {
        bool near_known = false;
        for (std::size_t i = 1; i < segments.size(); ++i) near_known = near_known || std::abs(frame - segments[i].start) <= tolerance;
        if (!near_known) out.push_back(frame);
    }
    return out;
}

std::string describe_suspected(const std::vector<int>& frames, double spf) {
    if (frames.empty()) return "";
    std::string text = "送信終了の印の後(局切替の疑い・CSM未取得): ";
    for (std::size_t i = 0; i < frames.size(); ++i) text += (i ? "、" : "") + one_decimal(frames[i] * spf) + "秒";
    return text;
}

}  // namespace keytool
}  // namespace t98
