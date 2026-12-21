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
// The 詳細 tab's summary of a configuration (app/config_preview.py: preview_config / _summarize with core/rf/backend_config.derive_rates,
// resolve_lo_offset) and the 受信方式 tab's overview (core/rf/reception_plan.overview). Replayed against the Python (tests/test_controller_profile_view.py).
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "bands.hpp"
#include "json.hpp"

namespace t98 {
namespace preview {

struct Rates { long long interp = 1, decim = 1; double post_resamp1 = 0, post_pfb = 0, demod_rate = 0, bin_width_error = 0; };
// DerivedRates (the channel map is not needed); throws std::runtime_error with the Python's ValueError text
Rates derive_rates(const nlohmann::json& config, const std::vector<Band>& bands);
double resolve_lo_offset(const nlohmann::json& config, const std::vector<Band>& bands);

struct Preview { bool ok = true; std::string summary, error; };
// `config` is the profile's configuration with the unit's calibration (and the band applied); `saved_calibration`: a frequency error override was given
Preview summarize(const nlohmann::json& config, bool saved_calibration, const std::vector<Band>& bands);

// preview_config(path, freq_err_offset_override, band): "" profile = no --config; band "" = none. `calibration_path` as in configure_state.
Preview preview_config(const std::string& profile, const std::optional<double>& freq_err_override, const std::string& band, const std::string& custom_bands, const std::string& calibration_path);

// the reception plan overview: `plan` is parse_reception()'s JSON ("" error: none)
nlohmann::ordered_json overview(const nlohmann::json& plan, const std::string& error, bool editable, const std::string& current_band, const std::vector<Band>& bands);

}  // namespace preview
}  // namespace t98
