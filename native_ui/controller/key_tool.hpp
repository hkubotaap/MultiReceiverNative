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
// The 記録確認ツール's instance handshake (core/audio/tool_instance.py: running, send_show, send_open) and its start (Controller._key_tool_process).
#pragma once
#include <string>

namespace t98 {
namespace key_tool {

bool running(const std::string& data_dir);                         // key_tool_instance.json names a live process
bool send_show(const std::string& data_dir);                       // a running tool showed its window
bool send_open(const std::string& data_dir, const std::string& recording);   // a running tool selected the recording

}  // namespace key_tool
}  // namespace t98
