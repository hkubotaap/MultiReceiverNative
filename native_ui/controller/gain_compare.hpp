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
// ゲイン比較 (stage 4h-4): the C++ twin of app/gain_compare.py (settings, the schedule and its run, the analysis of the finished windows, the result files and
// the window's texts). Replayed against the Python (tests/test_controller_gain_compare.py).
#pragma once
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace gain_compare {

constexpr double SettleSec = 10.0, FloorSampleSec = 5.0, MatchSec = 3.0, WeakDb = 10.0;
constexpr int MinFrames = 10, MinCalls = 5;

struct GainSetting {
    bool automatic = false;
    double gain_db = 0.0;
    std::string label() const;
    bool operator==(const GainSetting& o) const { return automatic == o.automatic && gain_db == o.gain_db; }
    static GainSetting parse(const std::string& text);   // throws std::invalid_argument
};

struct Window {
    GainSetting setting;
    double start = 0, end = 0;   // wall times (the start is after settling)
    std::vector<double> floors;
};

class Run {
public:
    Run(const std::vector<GainSetting>& settings, double dwell_sec, int rounds);
    std::vector<std::pair<GainSetting, double>> steps;
    int index = -1;
    std::optional<double> step_until;
    std::vector<Window> windows;
    double floor_at = 0.0;
    std::optional<double> started_wall;
    bool finished() const { return index >= static_cast<int>(steps.size()); }
    const GainSetting* current() const { return index >= 0 && index < static_cast<int>(steps.size()) ? &steps[static_cast<std::size_t>(index)].first : nullptr; }
    double remaining(double now) const;
    // the setting to apply now (only when it changes)
    std::optional<GainSetting> tick(double now, double wall, std::optional<double> floor_db);
    void stop(double wall);
};

struct SettingResult {
    std::string label;
    int calls = 0;
    std::optional<double> level_db, loss_median, loss_mean, crc_mean, weak_share, floor_dbfs;
    int paired_csms = 0;
    std::optional<double> paired_loss_diff;
};

std::vector<GainSetting> parse_settings(const std::string& text);
std::string total_text(const std::string& text, int dwell_min, int rounds);
std::vector<GainSetting> check_start(const std::string& text);   // throws std::invalid_argument with the user's message
std::string progress_text(const Run& run, double now);
std::optional<int> best_index(const std::vector<SettingResult>& results);
std::vector<std::vector<std::string>> result_rows(const std::vector<SettingResult>& results);
std::string summary_text(const std::string& message, const std::vector<SettingResult>& results, const std::string& path);
std::optional<double> spectrum_floor_db(const nlohmann::json& state);

std::vector<SettingResult> analyze(const std::string& data_dir, const std::vector<Window>& windows);
// writes <folder>/gain_compare_<stamp>.csv; the path, or empty when it cannot be written
std::string save_results(const std::string& folder, const std::vector<Window>& windows, const std::vector<SettingResult>& results);

extern const char* const kDefaultCandidates;
extern const char* const kIntro;
extern const char* const kCandidatesTip;
extern const char* const kDwellTip;
extern const char* const kRoundsTip;
extern const char* const kTableTip;
extern const char* const kHeaders[9];

}  // namespace gain_compare
}  // namespace t98
