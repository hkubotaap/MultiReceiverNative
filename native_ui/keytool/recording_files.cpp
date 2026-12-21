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
#include "recording_files.hpp"

#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <set>

#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;

namespace {
bool is_digits(const std::string& s) { return !s.empty() && std::all_of(s.begin(), s.end(), [](unsigned char c) { return c >= '0' && c <= '9'; }); }
std::string join(const std::string& a, const std::string& b) { return (fs::path(P(a)) / P(b)).u8string(); }
std::string lowered(std::string s) { for (auto& c : s) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a'); return s; }
bool exists(const std::string& path) { std::error_code ec; return fs::exists(P(path), ec); }
}  // namespace

Layout layout_for(const std::string& data_dir) { return {data_dir, join(data_dir, "raw"), join(data_dir, "edu"), join(data_dir, "rec")}; }

std::vector<FileEntry> list_files(const std::string& root, const std::string& ext) {
    std::vector<FileEntry> out;
    std::error_code ec;
    if (!fs::is_directory(P(root), ec)) return out;
    std::vector<fs::path> pending{P(root)};
    while (!pending.empty()) {
        const fs::path folder = pending.back();
        pending.pop_back();
        fs::directory_iterator it(folder, fs::directory_options::skip_permission_denied, ec);
        if (ec) { ec.clear(); continue; }
        for (const auto& entry : it) {
            std::error_code e;
            if (entry.is_directory(e) && !entry.is_symlink(e)) { pending.push_back(entry.path()); continue; }
            const std::string name = entry.path().filename().u8string();
            if (name.size() < ext.size() || name.compare(name.size() - ext.size(), ext.size(), ext) != 0) continue;
            FileEntry file;
            file.path = entry.path().u8string();
            file.size = static_cast<std::int64_t>(entry.file_size(e));
            if (e) continue;
            const auto time = entry.last_write_time(e);
            if (e) continue;
            file.mtime_ns = static_cast<std::int64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count()) - 11644473600000000000LL;   // the file clock counts from 1601; Python's st_mtime_ns from 1970
            out.push_back(std::move(file));
        }
    }
    return out;
}

std::string file_name(const std::string& path) { const auto cut = path.find_last_of("\\/"); return cut == std::string::npos ? path : path.substr(cut + 1); }

std::string name_date(const std::string& path) {
    const std::string b = file_name(path);
    return b.size() >= 8 && is_digits(b.substr(0, 8)) ? b.substr(0, 8) : "";
}

std::string day_folder(const std::string& name) {
    const std::string b = file_name(name);
    return b.size() >= 8 && is_digits(b.substr(0, 8)) ? b.substr(0, 4) + "-" + b.substr(4, 2) + "-" + b.substr(6, 2) : "";
}

std::string recording_base(const std::string& path) {
    const std::string b = file_name(path);
    const auto dot = b.find_last_of('.');
    return dot == std::string::npos || dot == 0 ? b : b.substr(0, dot);
}

std::optional<double> raw_duration_from_size(std::int64_t size) {
    if (size < 32) return std::nullopt;
    const std::int64_t frames = std::max<std::int64_t>(0, size - 52) / 36;
    return static_cast<double>(frames * 4 * 160) / 8000.0;   // one frame = 4 x 160 samples at 8 kHz
}

HeaderInfo read_header_info(const std::string& path) {
    HeaderInfo info;
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return info;
    char h[52] = {0};
    in.read(h, 52);
    const std::size_t got = static_cast<std::size_t>(in.gcount());
    const std::string magic(h, std::min<std::size_t>(8, got));
    std::string csm;
    if (magic == "T98RAW02" || magic == "T98RAW03") {   // v02 and v03 hold the CSM at 32:48
        const std::string field(h + 32, h + std::min<std::size_t>(48, got < 32 ? 32 : got));
        csm = field.substr(0, field.find('\0'));
        while (!csm.empty() && (csm.back() == ' ' || csm.back() == '\t' || csm.back() == '\n' || csm.back() == '\r')) csm.pop_back();   // str.strip() of the decoded text
        std::size_t lead = 0;
        while (lead < csm.size() && (csm[lead] == ' ' || csm[lead] == '\t' || csm[lead] == '\n' || csm[lead] == '\r')) ++lead;
        csm = csm.substr(lead);
    } else if (magic != "T98RAW01") {
        return info;
    }
    if (got < 16) return info;
    std::int64_t freq = 0;
    std::memcpy(&freq, h + 8, 8);
    info.freq_hz = freq;
    info.csm = csm;
    if (magic == "T98RAW03" && got >= 49) info.secret = h[48] == 2 ? std::optional<bool>(true) : h[48] == 1 ? std::optional<bool>(false) : std::nullopt;
    info.ok = true;
    return info;
}

std::string edu_path(const Layout& layout, const std::string& base) {
    const std::string sub = day_folder(base);
    if (!sub.empty()) {
        const std::string p = join(join(layout.edu, sub), base + ".jsonl");
        if (exists(p)) return p;
    }
    const std::string p = join(layout.edu, base + ".jsonl");
    return exists(p) ? p : "";
}

std::vector<std::string> recording_files(const Layout& layout, const std::string& raw_path) {
    const std::string base = recording_base(raw_path);
    std::vector<std::string> files{raw_path};
    const std::string ep = edu_path(layout, base);
    if (!ep.empty()) files.push_back(ep);
    const std::string sub = day_folder(base);
    std::vector<std::string> folders;
    if (!sub.empty()) folders.push_back(join(layout.rec, sub));
    folders.push_back(layout.rec);
    for (const auto& folder : folders) {
        std::error_code ec;
        if (!fs::is_directory(P(folder), ec)) continue;
        std::vector<std::string> names;
        for (const auto& entry : fs::directory_iterator(P(folder), ec)) names.push_back(entry.path().filename().u8string());
        std::sort(names.begin(), names.end());   // sorted(os.listdir(d)): by code point
        for (const auto& name : names) {
            const std::string low = lowered(name);
            if (low.size() >= 4 && low.compare(low.size() - 4, 4, ".wav") == 0 && (name == base + ".wav" || name.compare(0, base.size() + 1, base + "_") == 0)) files.push_back(join(folder, name));
        }
    }
    return files;
}

DeleteResult delete_recordings(const Layout& layout, const std::vector<std::string>& raw_paths, const Recycle& recycle) {
    // a raw that cannot be moved keeps its other files (no list that disagrees with its contents); files already gone count as deleted
    std::map<std::string, std::vector<std::string>> groups;
    for (const auto& raw : raw_paths) groups[raw] = recording_files(layout, raw);
    auto move = [&](const std::vector<std::string>& paths, DeleteResult& result) {
        std::vector<std::string> pending;
        for (const auto& p : paths) {
            std::error_code ec;
            if (!fs::exists(fs::symlink_status(P(p), ec))) result.moved.push_back(p); else pending.push_back(p);
        }
        constexpr std::size_t kBatch = 200;
        for (std::size_t start = 0; start < pending.size(); start += kBatch) {
            const std::vector<std::string> chunk(pending.begin() + static_cast<std::ptrdiff_t>(start), pending.begin() + static_cast<std::ptrdiff_t>(std::min(pending.size(), start + kBatch)));
            const int code = recycle(chunk);
            for (const auto& p : chunk) {
                std::error_code ec;
                if (fs::exists(fs::symlink_status(P(p), ec))) result.errors.emplace_back(p, "移動できませんでした（使用中の可能性・コード " + std::to_string(code) + "）");
                else result.moved.push_back(p);
            }
        }
    };
    DeleteResult first;
    std::vector<std::string> raws;
    for (const auto& raw : raw_paths) raws.push_back(raw);
    move(raws, first);
    DeleteResult out;
    out.moved = first.moved;
    out.errors = first.errors;
    std::vector<std::string> extras;
    for (const auto& raw : first.moved) for (std::size_t i = 1; i < groups[raw].size(); ++i) extras.push_back(groups[raw][i]);
    DeleteResult second;
    move(extras, second);
    for (auto& e : second.errors) out.errors.push_back(std::move(e));
    return out;
}

}  // namespace keytool
}  // namespace t98
