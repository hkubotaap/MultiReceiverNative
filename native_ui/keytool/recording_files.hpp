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
// The recording tool's file layer (key_tool.py: _list_files, raw_duration_from_size, read_header_info, _edu_path, recording_files, delete_recordings, _name_date):
// which recordings exist (raw / edu / rec in their day folders), a recording's length from its size, its header and the files that belong to it.
// Compared with the Python on temporary trees by tests/test_keytool_files_native.py.
#pragma once
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace t98 {
namespace keytool {

struct Layout { std::string data, raw, edu, rec; };
Layout layout_for(const std::string& data_dir);   // data\raw, data\edu, data\rec

struct FileEntry { std::string path; std::int64_t size = 0, mtime_ns = 0; };
// every *ext below root (day sub folders and the old flat layout), unordered: _list_files
std::vector<FileEntry> list_files(const std::string& root, const std::string& ext);

std::string file_name(const std::string& path);           // the part after the last \ or /
std::string name_date(const std::string& path);           // "yyyyMMdd" at the start of the file name, else ""
std::string day_folder(const std::string& name);          // "yyyyMMdd_..." -> "yyyy-MM-dd", else ""
std::string recording_base(const std::string& path);      // the file name without its extension
std::optional<double> raw_duration_from_size(std::int64_t size);   // seconds from the file size alone

struct HeaderInfo { std::optional<std::int64_t> freq_hz; std::optional<std::string> csm; std::optional<bool> secret; bool ok = false; };
HeaderInfo read_header_info(const std::string& path);     // the first 52 bytes: frequency, CSM, secret flag (v03 only)

std::string edu_path(const Layout& layout, const std::string& base);    // "" when there is none
// the raw file, its edu and the rec WAVs of the same call (the base name or base_ prefix)
std::vector<std::string> recording_files(const Layout& layout, const std::string& raw_path);
struct DeleteResult { std::vector<std::string> moved; std::vector<std::pair<std::string, std::string>> errors; };
using Recycle = std::function<int(const std::vector<std::string>&)>;
DeleteResult delete_recordings(const Layout& layout, const std::vector<std::string>& raw_paths, const Recycle& recycle);

}  // namespace keytool
}  // namespace t98
