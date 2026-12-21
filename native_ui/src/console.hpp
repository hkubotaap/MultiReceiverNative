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
#include "imgui.h"
#include "renderer.hpp"
#include "audio_window.hpp"
#include "perf_window.hpp"
#include "usage_window.hpp"
#include "cleanup_window.hpp"
#include "gain_window.hpp"
#include "patrol_window.hpp"
#include "eye_window.hpp"
#include "compare_window.hpp"
#include "band_window.hpp"
#include "profile_tools.hpp"

namespace t98 {
// Main-window run console, settings panel, process strip and status bar of the
// original Qt MainWindow (control_console.py / main_window.py), drawn with ImGui.
struct ConsoleState {
    int squelch = -50, volume = 100, gain = 30;
    bool voice_output = true, auto_gain = true, hardware_agc = true;
    double voice_output_pending_until = 0;
    bool patrol_wanted = false;       // 巡回: the box shows the clicked value until the controller's status agrees (or 3 s pass)
    double patrol_pending_until = 0;
    bool settings_open = true;
    bool tools_open = false;
    bool web_open = false;            // Web記録確認 window (independent of テスト・解析)
    int select_tools_tab = -1;
    int capture_seconds = -1;        // 受信信号の記録: value while typing
    char trigger_uc_add[64] = {}, trigger_ch_filter[32] = {}, trigger_freq[128] = {};   // 条件付き記録: the text fields
    std::string trigger_freq_seen;      // the controller value they were last filled from
    int trigger_keep = -1;           // 条件付き記録: kept files while typing
    std::string last_state;
    nlohmann::json applied;   // status the editable values were last taken from
    // Settings panel tabs (status["tuner"]); per-profile values and app-wide receive options.
    char antenna[65] = {}, freq_err[32] = {};
    bool bias_tee = false, call_hold = false, weak_demod = false, dual_demod = false, freq_auto = false;
    int gain_max = 0;
    bool confirm_bias_tee = false;   // the Qt warning box before powering the antenna port
    nlohmann::json tuner_applied;
    int select_tab = -1;             // settings tab to open once (--settings-tab, for captures)
    AudioWindowState audio;          // 音声設定… window
    PerfWindowState perf;            // 処理状況モニタ (status bar button)
    UsageWindowState usage;          // 利用監視… window
    CompareWindowState compare;      // ゲインを比較… window
    BandWindowState bands;           // 帯域の追加・編集… window
    EyeWindowState eye;              // アイパターン… window
    PatrolWindowState patrol;        // 巡回の「…」 window
    CleanupWindowState cleanup;      // データ整理… window
    GainWindowState gain_monitor;    // ゲインの動き… window
    ProfileToolsState profile_tools; // profile buttons, 使用する機器, 詳細 tab
};
void draw_console(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& state);
void draw_gain_controls(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& state);
void draw_settings_panel(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& state);
void draw_tools_window(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& state);
void draw_web_window(ControllerClient& client, const nlohmann::json& status, float dpi, ConsoleState& state);
void draw_process_strip(const nlohmann::json& status, float dpi);
void draw_history_header(int active, int total, int recent, float dpi);
// Role bits per snapshot channel from the controller status (slots -> indices).
std::vector<uint8_t> channel_roles(const nlohmann::json& status, const Replay& trace);
// The right-click role menu of the history grid (channel_roles.build_role_menu).
void draw_role_menu(ControllerClient& client, const nlohmann::json& status, const Replay& trace,
                    HistorySelection& selection, const std::vector<uint8_t>& roles, float dpi);
// Screen centre of the first role-menu entry while the menu is open (internal input test).
extern ImVec2 role_menu_probe; extern bool role_menu_open;
std::string selection_text(const Replay& trace, const HistorySelection& selection);
// QCheckBox as Fusion draws it with the app palette (honours BeginDisabled).
bool fusion_checkbox(const char* label, bool* value, const char* tip = nullptr);
float status_bar_height(float dpi);
// ``notice``: the line of a fresh notice (Qt shows notices in the status bar for 15 s).
void draw_status_bar(const nlohmann::json& status, float dpi, const std::string& notice = std::string());
void draw_playing_levels(const nlohmann::json& status, float dpi, float reserved_right);   // right end of the status bar, left of reserved_right
}
