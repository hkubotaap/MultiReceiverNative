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
#include "band_editor.hpp"
#include "controller_client.hpp"
#include <memory>
#include <string>

namespace t98 {
// 帯域の管理. The edit runs here (band_editor.hpp); the controller only supplies the bands at opening and
// reloads custom_bands.json after a save. Opened by the band combo's 帯域の追加・編集….
struct BandWindowState {
    bool open = false, sent_open = false, closing = false;
    std::unique_ptr<bands::Editor> editor;   // while the window is open
    std::string loaded;            // the form the text fields were filled from (key + values)
    char name[160] = {}, group[64] = {}, memo[160] = {};
    double first = 0, last = 0;
    int count = 1, first_number = 1;
};
void draw_band_window(ControllerClient& client, const nlohmann::json& status, float dpi, BandWindowState& state);
}
