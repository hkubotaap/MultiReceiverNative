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
#include <set>
#include <string>

namespace t98 {
// データ整理 (app/data_cleanup_window.py). The controller builds the inventory while this window is open,
// moves the chosen data to the recycle bin and runs the automatic clean-up (1 min after start, then hourly).
struct CleanupWindowState {
    bool open = false, sent_open = false;
    std::set<std::string> days;                // selected days
    std::string anchor;                        // Shift+click range start
    std::set<std::string> kinds;               // 消す種類
    int keep_edit[5] = {-1, -1, -1, -1, -1};   // values while typing
    double cap_edit = -1;
};
void draw_cleanup_window(ControllerClient& client, const nlohmann::json& status, float dpi, CleanupWindowState& state);
}
