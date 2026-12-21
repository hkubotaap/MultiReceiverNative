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
// core/analysis/reception_levels.py in C++: a recording's reception level (dB above the noise floor) from the usage monitor's call log (monitor/usage_<day>.csv, "受信レベル(dB)").
// A recording starts with the call's first speech: the call on the same frequency whose [start - 3 s, end + 3 s] holds the recording's start and begins nearest to it. tests/test_keytool_levels_native.py.
#pragma once
#include <chrono>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace t98 {
namespace keytool {

struct Call { double start, end, level; };
using CallsByFrequency = std::map<long long, std::vector<Call>>;   // sorted by (start, end, level)

// recording_key: (start epoch seconds with the microseconds, frequency Hz) from the file name; nullopt when it does not read
std::optional<std::pair<double, long long>> recording_key(const std::string& path);
CallsByFrequency parse_usage_log(const std::string& path);

class ReceptionLevels {
public:
    explicit ReceptionLevels(const std::string& data_dir);
    void refresh();                                         // stat the logs again at the next lookup
    std::optional<double> level_db(const std::string& path);
private:
    const CallsByFrequency& calls(const std::string& day);
    struct Day { long long size = -1, mtime_ns = 0; CallsByFrequency calls; bool present = false; };
    std::string monitor_dir_;
    std::map<std::string, Day> days_;
    std::map<std::string, std::chrono::steady_clock::time_point> checked_;
    std::mutex lock_;
};

}  // namespace keytool
}  // namespace t98
