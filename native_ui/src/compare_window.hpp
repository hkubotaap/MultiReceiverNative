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
// ゲイン比較 (app/gain_compare_dialog.py). The controller runs the comparison (it goes on with the window
// closed), restores the gain and analyses the calls; this window edits the form and shows the table.
struct CompareWindowState {
    bool open = false, loaded = false;
    char candidates[256] = {};
    int selected = -1;     // table row
};
void draw_compare_window(ControllerClient& client, const nlohmann::json& status, float dpi, CompareWindowState& state);
}
