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
#include "gain_history.hpp"

#include <cmath>
#include <cstdio>

namespace t98 {
namespace {

using json = nlohmann::json;

bool finite_number(const json& state, const char* key) {
    const auto it = state.find(key);
    return it != state.end() && it->is_number() && std::isfinite(it->get<double>());
}

bool valid_state(const json& state) {
    if (!state.is_object()) return false;
    for (const char* key : {"seq", "rms_dbfs", "clip", "gain_db"}) if (!finite_number(state, key)) return false;
    const double clip = state["clip"].get<double>();
    const auto automatic = state.find("auto");
    return clip >= 0 && clip <= 1 && automatic != state.end() && automatic->is_boolean();
}

double round2(double x) { char b[64]; std::snprintf(b, sizeof b, "%.2f", x); return std::strtod(b, nullptr); }

// the report as sent: a non-finite number in an unchecked field becomes null
json finite(const json& state) {
    json out = json::object();
    for (const auto& [key, value] : state.items()) out[key] = value.is_number_float() && !std::isfinite(value.get<double>()) ? json(nullptr) : value;
    return out;
}

bool python_true(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0.0;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    return !v.empty();
}

}  // namespace

bool GainHistory::feed(const json& state, double now) {
    if (!valid_state(state)) return false;
    const double seq = state["seq"].get<double>();
    if (last_seq_ && *last_seq_ == seq) return false;
    last_seq_ = seq;
    entries_.emplace_back(now, state);
    while (!entries_.empty() && now - entries_.front().first > HistorySec) entries_.pop_front();
    return true;
}

void GainHistory::clear() {
    entries_.clear();
    last_seq_.reset();
}

nlohmann::ordered_json GainHistory::view(double now) const {
    using ojson = nlohmann::ordered_json;
    ojson points = ojson::array();
    for (const auto& [at, raw] : entries_) {
        const json s = finite(raw);
        const auto decision = s.find("decision");
        const auto step = s.find("step_db");
        const auto squelch = s.find("squelch_db");
        ojson step_value = step != s.end() && python_true(*step) ? ojson::parse(step->dump()) : ojson(0);
        ojson squelch_value = squelch != s.end() && (squelch->is_number() || squelch->is_boolean()) ? ojson::parse(squelch->dump()) : ojson(nullptr);
        points.push_back(ojson::array({round2(now - at), round2(s["rms_dbfs"].get<double>()), ojson::parse(s["clip"].dump()), ojson::parse(s["gain_db"].dump()),
                                       decision != s.end() ? ojson::parse(decision->dump()) : ojson(nullptr), step_value, squelch_value}));
    }
    ojson limits = {{"overload", -18.0}, {"quiet", -36.0}, {"restore", -24.0}, {"clip_fraction", 0.001}, {"quiet_windows", 3}, {"hot_call_windows", 2}};
    return {{"state", entries_.empty() ? ojson(nullptr) : ojson::parse(finite(entries_.back().second).dump())}, {"limits", limits}, {"points", points}};
}

}  // namespace t98
