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
// 帯域の巡回 (app/band_patrol_dialog.py): edits a copy of status.patrol_settings; OK sends patrol_settings.
struct PatrolWindowState {
    bool open = false, loaded = false;
    std::set<std::string> bands;
    int dwell = 30, hang = 5, max_stay = 300;
    bool hold = true;
    std::string problem;   // why OK was refused
};
void draw_patrol_window(ControllerClient& client, const nlohmann::json& status, float dpi, PatrolWindowState& state);
}
