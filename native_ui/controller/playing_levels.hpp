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
// The levels of the channels being played, for the window's status bar: the C++ twin of core/ui/controller.py Controller._playing_tick with
// app/station_quality.py ChannelLevels and core.rf.channel_plan.channel_labels / core.rf.spectrum.channel_levels. Replayed against the Python
// (tests/test_controller_playing.py).
#pragma once
#include <cstdint>
#include <map>
#include <string>
#include <utility>
#include <vector>

#include "bands.hpp"
#include "frame.hpp"
#include "json.hpp"

namespace t98 {

// channel_labels: the display labels of a {slot: frequency} raster; a known band's own labels, else "CH%02d" of the slot
std::map<int, std::string> channel_labels(const std::vector<Band>& bands, const std::vector<std::pair<int, std::int64_t>>& slot_frequency);

// Each channel's level above the noise floor from the latest published spectrum (ChannelLevels).
class ChannelLevels {
public:
    // {slot: dB above the floor}; empty without a spectrum
    std::map<int, double> levels(const nlohmann::json& spectrum, const std::vector<DisplayChannel>& columns);

private:
    nlohmann::json sequence_ = nullptr;
    std::map<int, double> levels_;
};

class PlayingLevels {
public:
    // One sample: the channels' cells (same order as ``channels``), the spectrum state of the aggregator and the labels. True when the
    // items changed and are due (at most every 0.4 s): the status must be published again.
    bool tick(const std::vector<DisplayChannel>& channels, const std::vector<DisplayCell>& cells, const nlohmann::json& spectrum,
              const std::map<int, std::string>& labels, double now);
    // [{label, replay, db}]
    const nlohmann::ordered_json& items() const { return items_; }

private:
    ChannelLevels channel_levels_;
    std::map<int, std::pair<double, long>> call_levels_;   // slot -> (sum, count) of the level while the current call is received
    std::map<int, bool> was_receiving_;
    nlohmann::ordered_json items_ = nlohmann::ordered_json::array();
    double published_ = 0.0;
};

}  // namespace t98
