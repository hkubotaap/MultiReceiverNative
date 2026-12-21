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
#include "usage_feed.hpp"

#include <cmath>

namespace t98 {
namespace {
using json = nlohmann::json;

double number_or(const json& state, const char* key, double fallback) {
    const auto it = state.find(key);
    if (it == state.end() || !it->is_number()) return fallback;
    return it->get<double>();
}
}  // namespace

std::vector<std::pair<double, json>> DqpskActivity::update(const std::vector<std::pair<json, json>>& states, double now) {
    std::vector<std::pair<double, json>> on_air;
    for (const auto& [frequency_json, state] : states) {
        if (!frequency_json.is_number() || !state.is_object()) continue;
        const double frequency = frequency_json.get<double>();
        const double bursts = number_or(state, "confirmed_bursts", 0.0);
        const auto found = seen_.find(frequency);
        double counted = found == seen_.end() ? bursts : found->second.first;
        std::optional<double> until = found == seen_.end() ? std::nullopt : found->second.second;
        if (bursts > counted) {   // a restarted count (new backend) is not a burst
            const double seconds = number_or(state, "burst_seconds", 0.0);
            until = now + std::min(MaxHoldSec, std::max(HoldSec, seconds));
        }
        seen_[frequency] = {bursts, until};
        if (until && now <= *until) on_air.emplace_back(frequency, state);
    }
    return on_air;
}

std::map<int, ChannelView> with_dqpsk(const std::map<int, ChannelView>& views, const std::vector<UsageColumn>& columns,
                                      const std::vector<std::pair<double, json>>& on_air) {
    if (on_air.empty()) return views;
    std::map<int, ChannelView> merged = views;
    for (const auto& [frequency, state] : on_air) {
        const UsageColumn* best = nullptr;
        for (const auto& column : columns) {
            if (!column.frequency_hz || *column.frequency_hz == 0.0) continue;
            if (!best || std::fabs(*column.frequency_hz - frequency) < std::fabs(*best->frequency_hz - frequency)) best = &column;
        }
        if (!best || std::fabs(*best->frequency_hz - frequency) > DqpskActivity::MatchToleranceHz) continue;
        const auto found = merged.find(best->channel_id);
        if (found != merged.end() && found->second.rx_status.is_string() && found->second.rx_status == "OPEN") continue;
        ChannelView view = found != merged.end() ? found->second : ChannelView{};
        view.channel_id = best->channel_id;
        view.rx_status = "OPEN";
        view.protocol_status = "DQPSK";
        view.audio_status = "DQPSK";
        const auto csm = state.find("burst_csm");
        view.csm = csm == state.end() ? json(nullptr) : *csm;
        view.sacch = nullptr;
        view.crc_percent = nullptr;
        view.playback_active = false;
        merged[best->channel_id] = std::move(view);
    }
    return merged;
}

std::map<int, ChannelView> usage_timeline(const std::map<int, ChannelView>& views, const std::vector<UsageColumn>& columns, DqpskActivity& activity,
                                          ChannelLevels& levels, const Aggregator& aggregator, double monotonic_now) {
    std::vector<std::pair<nlohmann::json, nlohmann::json>> states;   // the activity reads plain JSON
    for (const auto& [frequency, state] : aggregator.dqpsk) states.emplace_back(frequency, nlohmann::json::parse(state.dump()));
    std::map<int, ChannelView> timeline = with_dqpsk(views, columns, activity.update(states, monotonic_now));
    std::vector<DisplayChannel> display;
    for (const auto& c : columns) display.push_back({c.channel_id, c.number, c.group, c.frequency_hz.value_or(0.0)});
    const auto by_slot = levels.levels(aggregator.spectrum, display);
    if (by_slot.empty()) return timeline;
    for (auto& [id, view] : timeline) {
        if (!(view.rx_status.is_string() && view.rx_status == "OPEN") || !view.signal_db.is_null()) continue;
        const auto level = by_slot.find(id);
        if (level != by_slot.end()) view.signal_db = level->second;
    }
    return timeline;
}

}  // namespace t98
