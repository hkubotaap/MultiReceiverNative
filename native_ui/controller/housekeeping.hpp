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
// core/pipeline/housekeeping.py in C++: the leftovers the receiver tidies up at each start (in the background): old `.pending` call folders (to the recycle bin),
// the placeholder files and stop folders of dead sessions in %TEMP%, and the diagnostic logs that grew too large. Tests: tests/test_controller_housekeeping.py.
#pragma once
#include <functional>
#include <string>
#include <vector>

namespace t98 {
namespace housekeeping {

constexpr double kPendingMaxAge = 24 * 3600, kTempMaxAge = 3600;
constexpr long long kLogMaxBytes = 4 << 20, kLogKeepBytes = 1 << 20;

// keeps the last `keep_bytes` (from a line start) of a log over `max_bytes`; true when it was trimmed
bool trim_log(const std::string& path, long long max_bytes = kLogMaxBytes, long long keep_bytes = kLogKeepBytes);
// recycles the `.pending` call folders untouched for `max_age`; returns how many (0 when the recycle failed)
using Recycle = std::function<bool(const std::vector<std::string>&)>;
int clean_pending(const std::string& data_dir, double now, double max_age, const Recycle& recycle);
// removes old idle-capture files and session stop folders from `temp_dir` and trims the logs; returns {removed, trimmed}
std::pair<int, int> clean_temp(const std::string& temp_dir, double now, double max_age = kTempMaxAge);
// everything above for the real %TEMP% and the recycle bin; never throws
void tidy(const std::string& data_dir);
// the same in a background thread (a start must not wait for it)
void tidy_in_background(const std::string& data_dir);

}  // namespace housekeeping
}  // namespace t98
