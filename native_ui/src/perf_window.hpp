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
#include "controller_client.hpp"
#include <deque>
#include <utility>

namespace t98 {
// 処理状況モニタ (app/perf_monitor_window.py). The controller measures RF rate, audio dropouts, CPU and
// stall reports (status["perf"]); the 画面 row is this window's own drawing interval.
struct PerfWindowState {
    bool open = false;
    int select_tab = -1;                          // --perf-tab, for captures
    std::deque<std::pair<double, double>> gaps;   // (time, seconds between frames) over the last 10 s
    double last_frame = 0;
    void frame(double now);                       // call once per rendered frame
    double worst_gap() const;
};
void draw_perf_window(ControllerClient& client, const nlohmann::json& status, float dpi, PerfWindowState& state);
// The status bar's right-hand 処理モニタ button; opens the window.
void draw_perf_status_button(const nlohmann::json& status, float dpi, PerfWindowState& state);
}
