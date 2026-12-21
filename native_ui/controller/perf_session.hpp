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
// 処理状況モニタ as the window sees it (stage 4g-2): the C++ twin of Controller._perf_tick, _perf_status and the perf request, on top of perf_monitor.
// Replayed against a Python Controller (tests/test_controller_perf.py).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <string>

#include "perf_monitor.hpp"
#include "preferences.hpp"

namespace t98 {

class PerfSession {
public:
    static constexpr double IntervalSec = 1.0;
    static constexpr std::size_t LogLines = 200;
    using Notify = std::function<void(const std::string& title, const std::string& body, const std::string& category)>;

    PerfSession(Preferences& preferences, perf::Sampler sampler, std::filesystem::path audio_log, std::filesystem::path stall_log);
    perf::PerfMonitor monitor;
    bool measuring = false;   // the stack was started with STD_T98_TIMING=1

    bool enabled() const;
    bool notify_enabled() const;
    // Controller._perf_tick: measure once a second while the monitor is on; true when a measurement was made (the status must be published)
    bool tick(double now, const nlohmann::json& spectrum, const perf::Timing& timing, const std::map<int, nlohmann::json>& channels,
              const std::map<std::string, std::uint32_t>& roles, const Notify& notify);
    nlohmann::ordered_json status(double now, bool running) const;
    // the perf request; throws std::runtime_error with the Python's message
    void apply(const nlohmann::json& request);
    void session_started();   // a new stack: measure afresh
    void session_stopped();

private:
    Preferences& preferences_;
    std::optional<perf::Snapshot> snapshot_;
    double perf_at_ = 0.0;
};

std::filesystem::path default_audio_health_log();   // %TEMP%\std-t98-audio-health.log
std::filesystem::path default_stall_log();          // %TEMP%\std-t98-stalls.log

}  // namespace t98
