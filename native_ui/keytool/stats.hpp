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
// key_tool.py compute_stats / render_dashboard in C++: the raw data of the statistics dashboard (sessions and edu CRC counts of every recording), with the
// per-recording cache data/stats_cache.json (the same file and entries as the Python). rx_log.csv (the SDR# version's log) is not read.
#pragma once
#include <atomic>
#include <functional>
#include <string>

#include "json.hpp"

namespace t98 {
namespace keytool {

// {"meta": {...}, "sessions": [[t, dur, freq, csm, secret_code, uc]], "edu": [[t, freq, frames, crc_ok]]}; throws std::runtime_error when nothing can be counted.
// `cache_path` empty = data_dir/stats_cache.json. progress(done, total) is called every 500 recordings.
nlohmann::ordered_json compute_stats(const std::string& data_dir, const std::string& cache_path = "", const std::function<void(int, int)>& progress = nullptr);

// the template with the statistics and the Chart.js address put in; false with a reason when the template cannot be read or the file cannot be written
bool render_dashboard(const nlohmann::ordered_json& stats, const std::string& template_path, const std::string& chartjs_src, const std::string& out_path, std::string* error);

}  // namespace keytool
}  // namespace t98
