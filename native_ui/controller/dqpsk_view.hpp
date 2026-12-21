/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// データ解析の表 (stage 4i-7): app/dqpsk_analysis.py (the table rows, the message labels, the saved session loader). Replayed against the Python (tests/test_controller_app.py,
// tests/test_controller_dqpsk_view.py).
#pragma once
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace dqpsk_view {

constexpr const char* kTitle = "π/4-DQPSK / RTCM3 受信・解析";
constexpr const char* kLiveText = "ライブ受信：CRC合格データを表示";
constexpr const char* kEmptyText = "データ受信を有効にして受信を開始すると解析結果を表示します。";
constexpr const char* kMessagesTip = "保存済みデータの各RTCM3電文を選び、フィールド解析結果を表示します。";
constexpr const char* kWholeSession = "セッション全体の解析結果";
extern const std::vector<std::string> kHeaders;
std::string note();

// throws std::runtime_error (KeyError / TypeError / ValueError of the Python) for a state that cannot be a row
std::vector<std::string> row_values(const nlohmann::ordered_json& state);
std::string details(const nlohmann::ordered_json& value);                // json.dumps(indent=2, ensure_ascii=False)
std::string message_label(const nlohmann::ordered_json& event);
// (metadata state, the last 500 packet events); throws std::runtime_error with the Python's message
std::pair<nlohmann::ordered_json, std::vector<nlohmann::ordered_json>> load_session(const std::string& filename);

}  // namespace dqpsk_view
}  // namespace t98
