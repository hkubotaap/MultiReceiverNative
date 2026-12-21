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
// ゲイン比較 as the window sees it (stage 4h-4): the C++ twin of the compare parts of core/ui/controller.py (_compare_status, _compare_start, _compare_tick,
// _compare_finish and the gain_compare_* requests), on top of gain_compare. The analysis runs on a worker thread. Replayed against a Python Controller
// (tests/test_controller_app.py, tests/test_controller_gain_compare.py).
#pragma once
#include <atomic>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "gain_compare.hpp"
#include "json.hpp"

namespace t98 {

// What the comparison needs of the controller and what it asks of it
struct CompareEnv {
    bool can_run = false;                // receiving locally or as a server
    bool running = false;                // the controller state is "running"
    std::string data_dir;
    std::function<void(const gain_compare::GainSetting&)> apply_gain;         // switch live (the controller's retry and its message)
    std::function<void()> restore_gain;                                       // back to the user's gain
    std::function<std::string()> message;                                     // the controller's status line
    std::function<void(const std::string&)> set_message;
    std::function<void(const gain_compare::GainSetting&)> use_gain;           // the controller's own gain request with this setting
    std::function<void(const std::string& folder)> open_folder;
};

class CompareSession {
public:
    CompareSession() = default;
    ~CompareSession();
    CompareSession(const CompareSession&) = delete;
    CompareSession& operator=(const CompareSession&) = delete;

    nlohmann::ordered_json status(bool can_run) const;
    // gain_compare_form / _start / _stop / _use / _folder; false when `action` is none of them. Throws std::runtime_error.
    bool apply(const std::string& action, const nlohmann::json& request, CompareEnv& env, double now, std::optional<double> floor, bool& publish);
    // Controller._compare_tick; true when the status changed
    bool tick(double now, double wall, std::optional<double> floor, CompareEnv& env);
    bool running() const { return run_.has_value(); }

private:
    void start(CompareEnv& env, double now, double wall, std::optional<double> floor);
    void finish(const std::string& message, CompareEnv& env);
    struct Done { std::string message, path, error; std::vector<gain_compare::SettingResult> results; bool failed = false; };
    nlohmann::ordered_json form_ = {{"candidates", gain_compare::kDefaultCandidates}, {"dwell_min", 5}, {"rounds", 2}};
    nlohmann::ordered_json view_ = {{"status", ""}, {"rows", nlohmann::ordered_json::array()}, {"best", nullptr}, {"summary", ""}, {"analysing", false}, {"labels", nlohmann::ordered_json::array()}};
    std::optional<gain_compare::Run> run_;
    std::vector<gain_compare::GainSetting> settings_;
    double next_ = 0.0;
    std::mutex mutex_;
    std::optional<Done> done_;
    std::vector<std::thread> workers_;
};

}  // namespace t98
