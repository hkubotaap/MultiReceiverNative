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
// The watchers of the receive loop: call-start notices (app/call_notifier.py through the C part native_ui/src/watch_logic.c; Controller._check_notifications)
// and the receive-health alerts (app/health_watch.py; Controller._check_health). They only decide; the queue of notices (ids, sounds) is still the
// follower's, so a notice leaves as {title, body, slot, category, entries}. Replayed against the Python (tests/test_controller_watchers.py).
#pragma once
#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "aggregator.hpp"
#include "json.hpp"

extern "C" {
#include "watch_logic.h"
}

namespace t98 {

struct Notice {
    std::string title, body, category = "call";
    std::optional<int> slot;
    std::vector<std::string> entries;   // the notify_entry_sounds keys that may give this notice its own sound, in priority order
};

// app.call_notifier.parse_csm_list / parse_user_codes (sorted, unique)
std::vector<std::string> parse_csm_list(const std::string& text);
std::vector<std::int64_t> parse_user_codes(const std::string& text);

// the channel facts the C notifier reads (wl_notifier_update's views)
std::vector<WlView> notifier_views(const std::map<int, ChannelView>& channels, const std::vector<std::pair<int, std::int64_t>>& slot_frequency);

class CallWatch {
public:
    CallWatch();
    ~CallWatch();
    CallWatch(const CallWatch&) = delete;
    CallWatch& operator=(const CallWatch&) = delete;
    // Controller._check_notifications: the notices for calls that started matching the audio settings' notify rules.
    // slot_frequency / labels: the running raster and its channel names.
    std::vector<Notice> update(const std::map<int, ChannelView>& channels, const nlohmann::ordered_json& values, const std::set<std::int64_t>& notify_frequencies,
                               const std::vector<std::pair<int, std::int64_t>>& slot_frequency, const std::map<int, std::string>& labels, double now);

private:
    WlNotifier* handle_;
};

class HealthWatch {
public:
    HealthWatch() { reset(0.0); }
    void reset(double now) { wl_health_reset(&state_, now); }
    // Controller._check_health: the alerts for the backend state and the residual frequency error
    std::vector<Notice> update(double now, const nlohmann::ordered_json& values, bool backend_stalled, const nlohmann::json& freq_error, bool active);

private:
    HealthState state_;
};

}  // namespace t98
