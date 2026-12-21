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
#pragma once
#include "frame_anatomy.hpp"

namespace t98::keytool::anatomy {
// Extract the uncoded 4FSK data slots, preserve gaps, and scan RTCM3 / NMEA / UBX.
// Does not pass raw stream bytes through the unrelated 80-bit CRC12 channel code.
// Null means cancellation; truncated explicitly marks a message-count limit.
Json analyze_gps(const Document& doc, const std::function<bool()>& cancelled = {}, std::size_t limit = 20000);
}  // namespace t98::keytool::anatomy
