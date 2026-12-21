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
// core/analysis/call_csm.py in C++: which CSM each stretch of a recording belongs to (two calls can end up in one recording).
#pragma once
#include <map>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace keytool {

constexpr int kMaxSyncErrors = 10;

struct CsmSegment {
    std::string csm;
    int start = 0;   // the first frame (80 ms each) of the stretch
    int end = 0;     // one past its last frame
};

// the segments from the recorded frame rows (raw order); empty when no sync burst carries a trustworthy CSM
std::vector<CsmSegment> csm_segments(const std::vector<nlohmann::ordered_json>& rows, int max_errors = kMaxSyncErrors);
std::vector<std::string> distinct_stations(const std::vector<CsmSegment>& segments);
// "CSM切替: CSM name 0.0〜1.0秒 → ..." ; empty for one station
std::string describe_csm(const std::vector<CsmSegment>& segments, const std::map<std::string, std::string>& aliases, double seconds_per_frame = 0.08);
// the frames after a transmission-end run (RICH M = 5) where the station may have changed without a CSM read there
std::vector<int> suspected_switches(const std::vector<nlohmann::ordered_json>& rows, const std::vector<CsmSegment>& segments, int tolerance = 3);
std::string describe_suspected(const std::vector<int>& frames, double seconds_per_frame = 0.08);

}  // namespace keytool
}  // namespace t98
