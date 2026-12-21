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
// 帯域の自動巡回 (stage 4f): the C++ twin of app/band_patrol.py (settings, BandPatrol) and the patrol parts of core/ui/controller.py
// (_patrol_status, the patrol / patrol_settings requests). The timing rule is the C part native_ui/src/watch_logic.c.
#pragma once
#include <set>
#include <string>
#include <vector>

#include "bands.hpp"
#include "json.hpp"
#include "preferences.hpp"

extern "C" {
#include "watch_logic.h"
}

namespace t98 {

struct PatrolSettings {
    std::vector<std::string> bands;   // the band keys to patrol, in the order of the band list
    long long dwell_sec = 30;
    bool hold = true;
    long long hang_sec = 5, max_stay_sec = 300;
};

PatrolSettings load_patrol(const Preferences& preferences, const std::vector<Band>& bands);
// check_patrol: the error text (ValueError) or empty
std::string check_patrol(const PatrolSettings& settings);
void save_patrol(Preferences& preferences, const PatrolSettings& settings);
// the `patrol_settings` status value
nlohmann::ordered_json patrol_status(const Preferences& preferences, const std::vector<Band>& bands);

class BandPatrol {
public:
    BandPatrol() { reset(0.0); }
    void reset(double now) { wl_patrol_reset(&state_, now); }
    void arrive(double now) { reset(now); }
    bool due(double now, const PatrolSettings& settings, bool active);
    // the band after `current` (empty current = none), or "" when there is no other band to go to
    std::string next_band(const std::string& current, const PatrolSettings& settings) const;
    std::set<std::string> skipped;   // bands that could not be switched to live (left out for this session)

private:
    PatrolState state_;
};

}  // namespace t98
