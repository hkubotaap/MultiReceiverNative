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
// 音声・録音設定 (app/audio_controls.py): labels, tooltips and ranges come from the controller's
// status["audio_schema"] (core/ui/audio_options.py), values from status["audio"].
struct AudioWindowState {
    bool open = false;
    int select_tab = -1;                  // --audio-tab, for captures
    char csms[512] = {}, user_codes[512] = {};
    nlohmann::json applied;               // status["audio"] the text fields were taken from
    std::set<long long> selected;         // channel table selection (frequencies)
    long long anchor = -1;                // Shift+click range start
    std::vector<long long> menu_targets;  // right-click menu rows
    // Device lists are shared by 無線機入力 and the tools window's 無線機テスト page.
    bool radio_shown = false, radio_confirmed = false;
    bool radio_input_visible = false, radio_test_visible = false, radio_test_shown = false;
    bool playback_visible = false;        // 再生 tab: its スピーカー list needs the same device listing
    int radio_seconds = 5;
    double radio_level = 1;               // typed output level (1 = take the controller's)
};
void draw_audio_window(ControllerClient& client, const nlohmann::json& status, float dpi, AudioWindowState& state);
void draw_radio_test_controls(ControllerClient& client, const nlohmann::json& status, float dpi, AudioWindowState& state);
void draw_recording_tools(ControllerClient& client, const nlohmann::json& status);
void sync_radio_bench_view(ControllerClient& client, AudioWindowState& state);
}
