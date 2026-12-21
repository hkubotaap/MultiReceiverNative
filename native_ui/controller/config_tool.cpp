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
// controller_config: stdin {"profile": path or "", "band": key or "", "custom_bands": path or ""} -> the part of
// Controller._configure that depends on the profile and the band (config, channels, gain values), as JSON.
#include <cmath>
#include <fstream>
#include <iostream>
#include <iterator>

#include "bands.hpp"
#include "u8fs.hpp"
#include "toml.hpp"

using nlohmann::json;
using namespace t98;

static bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}

static double as_double(const json& v) { return v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : v.get<double>(); }

static void encode_non_finite(json& v) {
    if (v.is_number_float() && !std::isfinite(v.get<double>())) {
        const double d = v.get<double>();
        v = json{{"__float__", std::isnan(d) ? "nan" : d < 0 ? "-inf" : "inf"}};
    } else if (v.is_array() || v.is_object()) {
        for (auto& item : v) encode_non_finite(item);
    }
}

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string profile = request.value("profile", ""), custom = request.value("custom_bands", "");
        std::string band_key = request.value("band", "");
        const auto bands = load_bands(custom);
        json config = default_config();
        if (!profile.empty()) {
            std::ifstream in(P(profile), std::ios::binary);
            if (!in) throw std::runtime_error("cannot open the profile");
            json document;
            std::string error;
            if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error)) throw std::runtime_error(error);
            config = config_from_toml(document);
        }
        if (!band_key.empty()) {
            if (const Band* b = find_band(bands, band_key)) config = apply_band(config, *b);
            else band_key.clear();
        }
        const json& sdr = config["sdr"];
        const json& ch = config["channelizer"];
        const Band* plan = !band_key.empty() ? find_band(bands, band_key) : nullptr;
        if (!plan) plan = band_for_raster(bands, as_double(sdr["center_freq"]), ch["channel_spacing"].get<int>(), ch["num_channels"].get<int>());
        json channels = json::array();
        if (plan) {
            for (const auto& c : plan->channels) channels.push_back({c.slot_id, c.channel_number, c.group, c.frequency_hz});
        } else {
            const int count = ch["num_channels"].get<int>();
            for (int i = 0; i < count; ++i)
                channels.push_back({i + 1, i + 1, "CH", as_double(sdr["center_freq"]) + (i - count / 2) * static_cast<double>(ch["channel_spacing"].get<int>())});
        }
        double gain = as_double(sdr["tuner_gain"]);
        const bool auto_gain = truthy(sdr["auto_gain"].is_null() ? sdr["agc"] : sdr["auto_gain"]);
        json hackrf = nullptr;
        if (sdr["driver"] == "hackrf") {
            hackrf = resolved_hackrf_gains(sdr);
            gain = hackrf["total"].get<double>();
        }
        json out = {{"ok", true}, {"band", band_key}, {"config", config}, {"channels", channels}, {"gain", gain}, {"auto_gain", auto_gain},
                    {"hardware_agc", truthy(sdr["agc"])}, {"squelch", as_double(config["demod"]["squelch_threshold"])},
                    {"hackrf_gains", hackrf}, {"plan", plan ? json(plan->key) : json(nullptr)}};
        encode_non_finite(out);
        std::cout << out.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
