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
#include "dqpsk_window.hpp"
#include "controller_client.hpp"
#include <string>

namespace t98 {
// The settings panel's profile buttons, the 使用する機器 row and the 詳細 tab (MainWindow profile tools).
struct ProfileToolsState {
    int template_index = 0;
    char name[128] = {}, backend_args[2048] = {};
    bool overwrite = false, args_loaded = false;
    char dqpsk_frequencies[512] = {}, dqpsk_directory[512] = {};
    bool dqpsk_loaded = false;
    DqpskWindowState dqpsk_window;   // 受信データ・保存済みデータを解析… window
    char rf_host[256] = {}, rf_token[256] = {};
    bool rf_loaded = false, rf_reveal = false;
    std::string rf_mode;
    std::string dialog;          // the open dialog: create, rename, duplicate, delete, detect, assign
};
// After the profile combo: 機器から作成… / ファイルを開く… / SDR を検出 / 管理, and their dialogs.
void draw_profile_buttons(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
// The 使用する機器 row under the profile row.
void draw_device_row(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
// The 詳細 tab: the effective settings and the extra backend arguments.
void draw_detail_tab(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
float profile_buttons_width();
// The データ受信 tab (DqpskControls settings; applied at the next start).
// The RF接続 tab (local / IP client / RF server).
void draw_rf_tab(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
// The 受信方式 tab: modulation and voice codec per band, stored in the profile ([reception]).
void draw_reception_tab(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
void draw_data_tab(ControllerClient& client, const nlohmann::json& status, float dpi, ProfileToolsState& state);
}
