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
// UTF-8 text <-> std::filesystem::path (the C++17 path constructor reads narrow text as the ANSI code page: profiles in Japanese folders must work).
#pragma once
#include <filesystem>
#include <string>

namespace t98 {
inline std::filesystem::path P(const std::string& utf8) { return std::filesystem::u8path(utf8); }
inline std::string U(const std::filesystem::path& p) { return p.u8string(); }
}  // namespace t98
