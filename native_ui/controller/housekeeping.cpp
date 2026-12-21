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
#include "housekeeping.hpp"

#include <windows.h>

#include <algorithm>
#include <chrono>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <thread>

#include "data_cleanup.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace housekeeping {

namespace fs = std::filesystem;

namespace {

const char* const kTempLogs[] = {"std-t98-audio-health.log", "std-t98-stalls.log", "std-t98-flywheel.log", "std-t98-key-tool-stalls.log", "std-t98-gui.log"};

double mtime_of(const fs::path& path, std::error_code& ec) {
    const auto t = fs::last_write_time(path, ec);
    if (ec) return 0;
    const auto since_epoch = std::chrono::duration<double>(t.time_since_epoch()).count();
    // file_clock counts from 1601 on Windows
    return since_epoch - 11644473600.0;
}

double newest_of(const fs::path& folder) {
    std::error_code ec;
    double newest = mtime_of(folder, ec);
    for (const auto& entry : fs::directory_iterator(folder, fs::directory_options::skip_permission_denied, ec)) {
        std::error_code e2;
        newest = std::max(newest, mtime_of(entry.path(), e2));
    }
    return newest;
}

bool starts_with(const std::string& text, const char* prefix) { return text.compare(0, std::char_traits<char>::length(prefix), prefix) == 0; }
bool ends_with(const std::string& text, const char* suffix) { const std::size_t n = std::char_traits<char>::length(suffix); return text.size() >= n && text.compare(text.size() - n, n, suffix) == 0; }

}  // namespace

bool trim_log(const std::string& path, long long max_bytes, long long keep_bytes) {
    std::error_code ec;
    const fs::path file = P(path);
    const auto size = fs::file_size(file, ec);
    if (ec || static_cast<long long>(size) <= max_bytes) return false;
    if (keep_bytes > static_cast<long long>(size)) return false;   // the Python seeks before the start of the file: an OSError, nothing is trimmed
    try {
        std::string tail;
        {
            std::ifstream in(file, std::ios::binary);
            in.seekg(-keep_bytes, std::ios::end);
            tail.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
        }
        const auto newline = tail.find('\n');
        tail = newline == std::string::npos ? tail : tail.substr(newline + 1);
        const fs::path temporary = file.string() + ".trim";
        { std::ofstream out(temporary, std::ios::binary | std::ios::trunc); out.write(tail.data(), static_cast<std::streamsize>(tail.size())); if (!out) throw std::runtime_error("write"); }
        fs::rename(temporary, file);   // replaces the log (os.replace)
        return true;
    } catch (const std::exception&) {
        std::error_code e2;
        fs::remove(fs::path(file.string() + ".trim"), e2);
        return false;
    }
}

int clean_pending(const std::string& data_dir, double now, double max_age, const Recycle& recycle) {
    const fs::path folder = P(data_dir) / ".pending";
    std::error_code ec;
    std::vector<std::string> stale;
    for (const auto& entry : fs::directory_iterator(folder, fs::directory_options::skip_permission_denied, ec)) {
        std::error_code e2;
        if (!entry.is_directory(e2) || entry.is_symlink(e2)) continue;
        if (now - newest_of(entry.path()) > max_age) stale.push_back(U(entry.path()));
    }
    if (ec) return 0;
    if (!stale.empty() && recycle(stale)) return static_cast<int>(stale.size());
    return 0;
}

std::pair<int, int> clean_temp(const std::string& temp_dir, double now, double max_age) {
    int removed = 0;
    std::error_code ec;
    std::vector<fs::directory_entry> entries;
    for (const auto& entry : fs::directory_iterator(P(temp_dir), fs::directory_options::skip_permission_denied, ec)) entries.push_back(entry);
    for (const auto& entry : entries) {
        const std::string name = U(entry.path().filename());
        std::error_code e2;
        const double modified = mtime_of(entry.path(), e2);
        if (e2 || now - modified <= max_age) continue;
        if (starts_with(name, "std-t98-iq-idle-") && ends_with(name, ".cf32") && entry.is_regular_file(e2)) {
            e2.clear();
            if (fs::remove(entry.path(), e2) && !e2) ++removed;
        } else if (starts_with(name, "std-t98-audio-stop-") && entry.is_directory(e2) && !entry.is_symlink(e2)) {
            e2.clear();
            fs::remove_all(entry.path(), e2);
            if (!e2) ++removed;   // still in use by a running session: left (the error)
        }
    }
    int trimmed = 0;
    for (const char* log : kTempLogs) trimmed += trim_log(U(P(temp_dir) / log)) ? 1 : 0;
    return {removed, trimmed};
}

void tidy(const std::string& data_dir) {
    try {
        wchar_t temp[MAX_PATH + 2];
        const DWORD n = GetTempPathW(MAX_PATH + 1, temp);
        std::wstring dir(temp, n);
        while (dir.size() > 1 && (dir.back() == L'\\' || dir.back() == L'/')) dir.pop_back();
        const double now = std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
        clean_temp(U(fs::path(dir)), now);
        if (!data_dir.empty()) clean_pending(data_dir, now, kPendingMaxAge, [](const std::vector<std::string>& paths) { return cleanup::shell_recycler()(paths) == 0; });
    } catch (const std::exception&) {}   // a start must not fail over housekeeping
}

void tidy_in_background(const std::string& data_dir) {
    std::thread([data_dir] { tidy(data_dir); }).detach();
}

}  // namespace housekeeping
}  // namespace t98
