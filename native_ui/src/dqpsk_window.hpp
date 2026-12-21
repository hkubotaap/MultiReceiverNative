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
// π/4-DQPSK / RTCM3 受信・解析 (DqpskAnalysis in app/dqpsk_controls.py): live receiver states or a saved
// session's metadata.json, its RTCM3 messages and the details of the selected row or message.
struct DqpskWindowState {
    bool open = false, sent_open = false;
    int selected = 0;      // table row
};
void draw_dqpsk_window(ControllerClient& client, const nlohmann::json& status, float dpi, DqpskWindowState& state);
}
