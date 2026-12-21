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
#pragma once
#include <cmath>
#include <stdexcept>
#include "json.hpp"

namespace t98 {
// Shared by the controller and planner: one interpretation of the wire geometry.
inline void validate_remote_metadata(const nlohmann::json& metadata, bool with_demod = true) {
    using json = nlohmann::json;
    auto fail = [](const char* text) { throw std::runtime_error(text); };
    auto positive = [](const json& v) { return v.is_number() && std::isfinite(v.get<double>()) && v.get<double>() > 0; };
    if (!metadata.is_object() || !metadata.contains("format") || !metadata["format"].is_string()) fail("Unsupported remote IQ format");
    const auto format = metadata["format"].get<std::string>();
    if (format != "cf32-le" && format != "cs16-scaled-le" && format != "cs8-scaled" && format != "frames-v1") fail("Unsupported remote IQ format");
    if (!metadata.contains("sample_rate") || !metadata.contains("center_freq") || !positive(metadata["sample_rate"]) || !positive(metadata["center_freq"])) fail("Invalid remote IQ rate or frequency");
    const json g = metadata.value("channelizer", json::object());
    if (!g.is_object() || g.size() != 4) fail("Invalid remote channelizer metadata");
    for (const char* key : {"num_channels", "pfb_num_channels", "resamp2_interp", "channel_spacing"}) {
        if (!g.contains(key)) fail("Invalid remote channelizer metadata");
        if (!g[key].is_number_integer()) fail("Remote channelizer values must be integers");
    }
    // Compare before narrowing, including unsigned JSON integers.
    const double n = g["num_channels"].get<double>(), p = g["pfb_num_channels"].get<double>(), i = g["resamp2_interp"].get<double>();
    if (!(n >= 1 && n <= 512 && p >= n && p <= 1024 && i >= 1 && i <= 32 && g["channel_spacing"] == 6250)) fail("Remote channelizer geometry exceeds supported limits");
    if (metadata["sample_rate"].get<double>() != p * 6250) fail("Remote IQ sample rate does not match channelizer geometry");
    if (with_demod) {
        const json d = metadata.value("demod", json::object());
        if (!d.is_object() || d.size() != 2 || !d.contains("squelch_threshold") || !d.contains("squelch_alpha")) fail("Invalid remote demodulation metadata");
        if (!d["squelch_threshold"].is_number() || !d["squelch_alpha"].is_number()) fail("Invalid remote squelch configuration");
        const double t = d["squelch_threshold"].get<double>(), a = d["squelch_alpha"].get<double>();
        if (!(std::isfinite(t) && t >= -100 && t <= 0 && std::isfinite(a) && a > 0 && a <= 1)) fail("Invalid remote squelch configuration");
    }
}
}
