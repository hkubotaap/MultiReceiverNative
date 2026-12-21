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
// The receive bands and the backend configuration the controller derives from a profile and a band key: the C++ twin of
// core.rf.channel_plan (BANDS, user bands, band_for_raster) and core.rf.backend_config (load_config_file, apply_band, the
// resolved_* values) together with the configuration part of Controller._configure. The built-in band table is generated
// from the Python one (app/tools/export_bands.py -> band_table.inc); test_controller_bands.py fails when it is stale.
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {

struct ChannelInfo {
    int slot_id = 0;
    std::string group;
    int channel_number = 0;
    std::int64_t frequency_hz = 0;
    std::string note, usage, era;
};

struct Band {
    std::string key, name, modulation = "4fsk", voice_codec = "auto";
    std::vector<ChannelInfo> channels;
    int count() const { return static_cast<int>(channels.size()); }
    std::int64_t center_hz() const { return key == "t99" ? (channels.front().frequency_hz + channels.back().frequency_hz) / 2 : channels[channels.size() / 2].frequency_hz; }
};

constexpr int kSpacingHz = 6250;
constexpr int kFullChannelCount = 97;
constexpr int kFullPfbChannels = 128;

// The built-in bands followed by the user bands of custom_bands_path (empty path: none). A user band whose key is a built-in
// key, or that fails validation, is skipped, as in load_custom_specs.
std::vector<Band> load_bands(const std::string& custom_bands_path);
// the valid user bands of the file as CustomBandSpec.to_dict() (key, name, first_hz, count, group, first_number, memo)
std::vector<nlohmann::json> load_custom_specs(const std::string& custom_bands_path);
const Band* find_band(const std::vector<Band>& bands, const std::string& key);
const Band* band_for_raster(const std::vector<Band>& bands, double center_freq, int spacing, int num_channels);

// BackendConfig as JSON: {"sdr": {...}, "channelizer": {...}, "demod": {...}} with every field present (defaults filled in).
// Throws std::runtime_error with the Python reason class: unknown keys / sections, a HackRF gain that is not a legal step.
nlohmann::json default_config();
nlohmann::json config_from_toml(const nlohmann::json& document);
nlohmann::json apply_band(const nlohmann::json& config, const Band& band);

// resolved_* values of the sdr section
double resolved_freq_err_offset(const nlohmann::json& sdr);
nlohmann::json resolved_hackrf_gains(const nlohmann::json& sdr);   // {"lna", "vga", "amp", "total"}
nlohmann::json hackrf_from_total(double total_db, bool amp);       // HackRFGains.from_total + "total"

}  // namespace t98
