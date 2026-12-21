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
// 帯域の管理 (stage 4i-8): the band_manager status key and the band_manager / bands_saved requests of core/ui/controller.py (_band_catalog, _bands_path, _bands_saved).
// The window edits custom_bands.json itself; the controller supplies the bands and reloads. Members of Controller; replayed against the Python (tests/test_controller_app.py).
#include <cstdio>
#include <filesystem>

#include "controller_app.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;

std::string channel_label(const ChannelInfo& c) {
    char number[16];
    std::snprintf(number, sizeof number, "%02d", c.channel_number);
    return (c.group != "" && c.group != "CH") ? c.group + " CH" + number : std::string("CH") + number;
}
}  // namespace

// Controller._bands_path: None (empty) when user bands are disabled
std::string Controller::bands_path() const {
    if (options_.memory_preferences) return U(P(audio_->data_dir()) / "custom_bands.json");
    return options_.custom_bands.empty() ? std::string() : U(P(options_.custom_bands).make_preferred());
}

json Controller::band_manager_status() const {
    if (!band_manager_open_) return {{"open", false}};
    json builtin = json::array();
    for (const auto& b : load_bands("")) {
        const auto& first = b.channels.front();
        const auto& last = b.channels.back();
        builtin.push_back({{"key", b.key}, {"name", b.name}, {"first_hz", first.frequency_hz}, {"last_hz", last.frequency_hz}, {"center_hz", b.center_hz()}, {"count", b.count()}, {"group", first.group},
                           {"first_number", first.channel_number}, {"first_label", channel_label(first)}, {"last_label", channel_label(last)}});
    }
    json custom = json::array();
    for (const auto& spec : load_custom_specs(options_.custom_bands)) custom.push_back(json::parse(spec.dump()));
    const std::string path = bands_path();
    return {{"open", true}, {"builtin", builtin}, {"custom", custom}, {"path", path.empty() ? json(nullptr) : json(path)}};
}

bool Controller::band_request(const std::string& action, const nlohmann::json& request) {
    if (action == "band_manager") {
        const auto it = request.find("open");
        if (it == request.end() || !it->is_boolean()) throw std::runtime_error("Invalid band manager request");
        band_manager_open_ = it->get<bool>();
        return true;
    }
    if (action != "bands_saved") return false;
    const auto keys = request.find("keys");
    if (keys == request.end() || !keys->is_array()) throw std::runtime_error("Invalid bands saved request");
    std::set<std::string> saved;
    for (const auto& key : *keys) {
        if (!key.is_string()) throw std::runtime_error("Invalid bands saved request");
        saved.insert(key.get<std::string>());
    }
    if (bands_path().empty()) throw std::runtime_error("ユーザー定義の帯域は保存できません（STD_T98_CUSTOM_BANDS が空）");
    // the bands are read from the file each time they are needed: reloading is only what follows from it
    if (!band_.empty() && !find_band(load_bands(options_.custom_bands), band_)) {
        band_.clear();
        preferences_->set("band", "");
    }
    if (state_ == "stopped") configure();
    else if (saved.count(band_)) message_ = "受信中の帯域の変更は、帯域を選び直すと反映します。";
    return true;
}

}  // namespace t98
