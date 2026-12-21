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
// The profile's [reception] table: the C++ twin of core.rf.reception_plan (parse, resolve). A plan is JSON
// {"default": choice, "bands": {key: choice}}; a choice holds codec, modulation and the optional on / off switches.
#pragma once
#include <optional>
#include <string>

#include "bands.hpp"

namespace t98 {

// ValueError of the Python parser -> std::runtime_error. A missing table (null) is all automatic.
nlohmann::json parse_reception(const nlohmann::json& table);

struct Resolved {
    std::string codec, modulation, codec_source, modulation_source;
    bool fsk = true, dqpsk = false, iq_channel = true, iq_manual = true, iq_trigger = true;
    nlohmann::json to_json() const;
};

// What one channel of `band` (nullptr: no band) at frequency_hz (nullopt: unknown) is received with.
Resolved resolve_reception(const nlohmann::json& plan, const Band* band, std::optional<double> frequency_hz, const std::vector<Band>& bands);
bool is_t99_frequency(const std::vector<Band>& bands, double frequency_hz);

}  // namespace t98
