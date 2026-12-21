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
// usage_monitor.OccupancyTracker in C++: the C part (native_ui/src/occupancy.c) with the .npz history file of the Python tracker (save / load
// byte-compatible in content: np.load reads what is written here, and this reads what np.savez_compressed wrote).
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

extern "C" {
#include "occupancy.h"
}

namespace t98 {

struct ChannelLoad {
    std::int64_t channel_id = 0;
    double now = 0, average = 0, peak = 0, low = 0, noise = 0;
    std::optional<double> peak_minute;
    std::int64_t calls = 0;
    std::vector<double> minutes;   // per-minute share, oldest first (NaN = not observed)
};

class OccupancyTracker {
public:
    OccupancyTracker();
    ~OccupancyTracker();
    OccupancyTracker(const OccupancyTracker&) = delete;
    OccupancyTracker& operator=(const OccupancyTracker&) = delete;

    void reset(const std::vector<std::int64_t>& channel_ids);
    const std::vector<std::int64_t>& channel_ids() const { return ids_; }
    // confirmed == nullptr: every open channel is confirmed
    void update(const std::vector<std::int64_t>& open_ids, double now, const std::vector<std::int64_t>* confirmed = nullptr);
    void pause();
    std::optional<double> started_at() const;
    std::vector<ChannelLoad> loads(double now, int window_minutes = 60) const;
    bool save(const std::string& path) const;
    bool load(const std::string& path);   // true when the saved history is of the same channel set

private:
    Occupancy* handle_;
    std::vector<std::int64_t> ids_;
};

}  // namespace t98
