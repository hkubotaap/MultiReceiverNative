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

namespace t98 {
// ゲインの動き (app/gain_monitor_window.py): input level against the auto-gain zones, the gain steps and
// why they moved, over the last 10 minutes (status["gain_monitor"] while this window is open).
struct ConsoleState;
struct GainWindowState {
    bool open = false, sent_open = false;
    nlohmann::json tuner_applied;
};
void draw_gain_window(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& console);
}
