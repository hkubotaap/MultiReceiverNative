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
// The control messages the controller sends the RF backend over its control socket (ipc/message_schema.Control*Packet):
// the same bytes, and nothing at all (nullopt) where the Python encoder raises. Plain C++17 + nlohmann/json.
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {

using Packet = std::optional<std::string>;

Packet encode_squelch(double threshold_db);
// gain: automatic / hardware AGC / manual, as ControlGainPacket (auto && hardware_agc = the device's own AGC)
Packet encode_gain(bool automatic, double gain_db, bool hardware_agc);
// HackRFGains validation (lna 0..40 in 8 dB steps, vga 0..62 in 2 dB steps), then the packet
Packet encode_hackrf_gain(bool automatic, double lna, double vga, bool amp);
Packet encode_correct_iq(bool enabled);
Packet encode_freq_auto(bool enabled);
Packet encode_auto_gain(bool call_hold, double max_gain_db);
Packet encode_call_channels(const std::vector<double>& frequencies, bool only);   // int(round(f)) each, banker's rounding
Packet encode_eye_channels(const std::vector<double>& channels, bool include_idle);   // int(c): truncated
Packet encode_band(double center_hz, long long num_channels);
Packet encode_iq_capture(double seconds, const std::string& path);

// One control as a JSON object {"type": "squelch", ...} (the replay tool and tests); nullopt for an unknown or invalid one
Packet encode_control(const nlohmann::json& control);

}  // namespace t98
