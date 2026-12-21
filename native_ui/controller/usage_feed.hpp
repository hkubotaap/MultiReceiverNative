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
// What the usage monitor is fed with at each poll (core/ui/controller.py Controller._feed_usage): the channel views with the π/4-DQPSK data bursts
// folded in as open channels (app/dqpsk_overlay.py DqpskActivity and with_dqpsk) and the level above the noise floor of the open channels
// (ChannelLevels). Replayed against the Python (tests/test_controller_usage.py).
#pragma once
#include <map>
#include <utility>
#include <vector>

#include "aggregator.hpp"
#include "playing_levels.hpp"
#include "usage_monitor.hpp"

namespace t98 {

// Which DQPSK targets are on the air, from the latest status per frequency
class DqpskActivity {
public:
    static constexpr double HoldSec = 0.5, MaxHoldSec = 3.0, MatchToleranceHz = 1000.0;
    // (frequency, state) pairs of the targets on the air at `now` (monotonic), in the order of `states`
    std::vector<std::pair<double, nlohmann::json>> update(const std::vector<std::pair<nlohmann::json, nlohmann::json>>& states, double now);
    void clear() { seen_.clear(); }

private:
    std::map<double, std::pair<double, std::optional<double>>> seen_;   // frequency -> (confirmed bursts counted, shown until)
};

// with_dqpsk: `views` plus an open DQPSK view for each target on the air (a channel already open keeps its own view)
std::map<int, ChannelView> with_dqpsk(const std::map<int, ChannelView>& views, const std::vector<UsageColumn>& columns,
                                      const std::vector<std::pair<double, nlohmann::json>>& on_air);

// the timeline one poll feeds the monitor: DQPSK folded in, open channels given their level
std::map<int, ChannelView> usage_timeline(const std::map<int, ChannelView>& views, const std::vector<UsageColumn>& columns, DqpskActivity& activity,
                                          ChannelLevels& levels, const Aggregator& aggregator, double monotonic_now);

}  // namespace t98
