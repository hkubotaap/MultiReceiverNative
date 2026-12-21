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
#include "reception_plan.hpp"

#include <cmath>
#include <stdexcept>

namespace t98 {
using nlohmann::json;

namespace {

const char* const kSwitches[] = {"fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger"};
const bool kSwitchDefaults[] = {true, false, true, true, true};

bool is_switch(const std::string& n) { for (auto s : kSwitches) if (n == s) return true; return false; }

bool allowed(const std::string& field, const json& v) {
    if (!v.is_string()) return false;
    const std::string s = v.get<std::string>();
    if (s == "auto") return true;
    if (field == "codec") return s == "ambe2" || s == "ralcwi" || s == "tokuder";
    return s == "4fsk" || s == "pi4qpsk";
}

json choice(const json& values, const std::string& where) {
    if (!values.is_object()) throw std::runtime_error("[" + where + "] は表にしてください。");
    json out = {{"codec", "auto"}, {"modulation", "auto"}};
    for (auto s : kSwitches) out[s] = nullptr;
    for (const auto& [name, value] : values.items()) {
        if (value.is_object()) continue;   // a band table under [reception]
        if (is_switch(name)) {
            if (!value.is_boolean()) throw std::runtime_error("[" + where + "] " + name + " は true / false にしてください。");
            out[name] = value;
            continue;
        }
        if (name != "codec" && name != "modulation") throw std::runtime_error("[" + where + "] の " + name + " は使えません。");
        if (!allowed(name, value)) throw std::runtime_error("[" + where + "] " + name + " は使えません。");
        out[name] = value;
    }
    return out;
}

// _pick: the first non-auto (value, source), else ("auto", the last source)
std::pair<std::string, std::string> pick(const std::vector<std::pair<std::string, std::string>>& levels) {
    for (const auto& [value, source] : levels) if (!value.empty() && value != "auto") return {value, source};
    return {"auto", levels.empty() ? "既定" : levels.back().second};
}

}  // namespace

json parse_reception(const json& table) {
    json plan = {{"default", choice(json::object(), "reception")}, {"bands", json::object()}};
    if (table.is_null()) return plan;
    plan["default"] = choice(table, "reception");
    for (const auto& [key, value] : table.items())
        if (value.is_object()) plan["bands"][key] = choice(value, "reception." + key);
    return plan;
}

bool is_t99_frequency(const std::vector<Band>& bands, double f) {
    if (!std::isfinite(f)) return false;
    const auto rounded = static_cast<std::int64_t>(std::nearbyint(f));
    for (const auto& b : bands)
        if ((b.key == "t99" || b.key.compare(0, 4, "t99_") == 0) && b.voice_codec == "tokuder")
            for (const auto& c : b.channels) if (c.frequency_hz == rounded) return true;
    return false;
}

Resolved resolve_reception(const json& plan, const Band* band, std::optional<double> frequency_hz, const std::vector<Band>& bands) {
    const json empty = choice(json::object(), "reception");
    const json& own = band && plan["bands"].contains(band->key) ? plan["bands"][band->key] : empty;
    const json& def = plan["default"];
    Resolved r;
    std::tie(r.codec, r.codec_source) = pick({{own["codec"], "プロファイル（帯域別）"}, {def["codec"], "プロファイル（既定）"},
                                              {band ? band->voice_codec : "auto", "帯域の定義"},
                                              {frequency_hz && is_t99_frequency(bands, *frequency_hz) ? "tokuder" : "auto", "周波数（STD-T99）"},
                                              {"auto", "既定（STD-T98）"}});
    std::tie(r.modulation, r.modulation_source) = pick({{own["modulation"], "プロファイル（帯域別）"}, {def["modulation"], "プロファイル（既定）"},
                                                        {band ? band->modulation : "4fsk", "帯域の定義"}});
    if (r.modulation == "auto") r.modulation_source = "帯域の定義";
    bool* targets[] = {&r.fsk, &r.dqpsk, &r.iq_channel, &r.iq_manual, &r.iq_trigger};
    for (int i = 0; i < 5; ++i) {
        const json& o = own[kSwitches[i]];
        const json& d = def[kSwitches[i]];
        *targets[i] = !o.is_null() ? o.get<bool>() : !d.is_null() ? d.get<bool>() : kSwitchDefaults[i];
    }
    return r;
}

json Resolved::to_json() const {
    return {{"codec", codec}, {"modulation", modulation}, {"codec_source", codec_source}, {"modulation_source", modulation_source},
            {"fsk", fsk}, {"dqpsk", dqpsk}, {"iq_channel", iq_channel}, {"iq_manual", iq_manual}, {"iq_trigger", iq_trigger}};
}

}  // namespace t98
