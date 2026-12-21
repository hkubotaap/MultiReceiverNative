/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
// ゲインの動き: the words for one second's gain_state from the RF backend (formerly app/app/gain_history.py's
// mode_text / gain_text / decision_text). The thresholds are core.rf.auto_gain's, sent by the controller with
// the history it keeps (gain_monitor.limits), so the words always match what the backend decided with.
#include "json.hpp"
#include <string>

namespace t98::gain {
struct Limits {
    double overload_dbfs = -18, quiet_dbfs = -36, restore_dbfs = -24, clip_fraction = .001;
    int quiet_windows = 3, hot_call_windows = 2;
};
extern const char* const NOTE;
extern const char* const WAITING;   // shown before the first report
Limits limits_from(const nlohmann::json& limits);
std::string mode_text(const nlohmann::json& state);
std::string gain_text(const nlohmann::json& state);
std::string decision_text(const nlohmann::json& state, const Limits& limits);
std::string format_g(double value, bool sign = false);   // Python format(value, "g") / "+g"
}  // namespace t98::gain
