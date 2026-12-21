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
#include "key_cache.hpp"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iterator>

extern "C" {
#include "key_store.h"
}
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

std::optional<Stamp> file_stamp(const std::string& path) {
    if (path.empty()) return std::nullopt;
    std::error_code ec;
    const auto size = fs::file_size(P(path), ec);
    if (ec) return std::nullopt;
    const auto time = fs::last_write_time(P(path), ec);
    if (ec) return std::nullopt;
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count() - 11644473600000000000LL;   // from 1601 to 1970
    return Stamp{static_cast<std::int64_t>(size), static_cast<std::int64_t>(ns)};
}

RecordingKeyCache::RecordingKeyCache(std::string path) : path_(std::move(path)) {
    std::ifstream in(P(path_), std::ios::binary);
    if (!in) return;
    const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    const json data = json::parse(text, nullptr, false);
    if (data.is_object()) {
        const auto version = data.find("version"), records = data.find("records");
        if (version != data.end() && version->is_number() && (version->get<double>() == 1 || version->get<double>() == 2) && records != data.end() && records->is_object()) records_ = *records;
    }
}

std::string RecordingKeyCache::identity(const std::string& recording) const {
    std::error_code ec;
    const fs::path absolute = fs::absolute(P(recording), ec).lexically_normal();
    const fs::path folder = fs::absolute(P(path_), ec).parent_path().lexically_normal();
    std::string out;
    if (absolute.root_name() == folder.root_name()) out = absolute.lexically_relative(folder).u8string();
    else out = absolute.u8string();
    for (auto& c : out) { if (c == '/') c = '\\'; else if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a'); }   // ntpath.normcase
    return out;
}

json RecordingKeyCache::context_for(const std::string& edu_path, long long binding) {
    const auto stamp = file_stamp(edu_path);
    return {{"analysis", 2}, {"edu", stamp ? json::array({stamp->first, stamp->second}) : json(nullptr)}, {"binding", binding}};
}

long long RecordingKeyCache::lookup(const std::string& recording, std::optional<long long> frequency, std::optional<long long> user_code, std::optional<Stamp> stamp,
                                    const std::optional<json>& context, const std::string& metadata_path) const {
    if (!stamp) return 0;
    const auto actual = file_stamp(recording);
    if (!actual || *actual != *stamp) return 0;
    if (context) {   // the analysis context is current when the companion edu has the stamp it was made with
        const auto edu = metadata_path.empty() ? std::nullopt : file_stamp(metadata_path);
        const json expected = edu ? json::array({edu->first, edu->second}) : json(nullptr);
        const auto recorded = context->find("edu");
        if (recorded == context->end() || *recorded != expected) return 0;
    }
    const auto row = records_.find(identity(recording));
    if (row == records_.end() || !row->is_object()) return 0;
    const auto s = row->find("stamp");
    if (s == row->end() || *s != json::array({stamp->first, stamp->second})) return 0;
    const auto f = row->find("frequency");
    if ((f == row->end() ? json(nullptr) : *f) != (frequency ? json(*frequency) : json(nullptr))) return 0;
    const auto u = row->find("uc");
    if ((u == row->end() ? json(nullptr) : *u) != (user_code ? json(*user_code) : json(nullptr))) return 0;
    if (context) { const auto c = row->find("context"); if (c == row->end() || *c != *context) return 0; }
    const auto key = row->find("key");
    if (key == row->end() || !key->is_string()) return 0;
    const std::string text = key->get<std::string>();
    std::int32_t parsed = 0;
    return t98_key_parse(text.data(), text.size(), 0, &parsed) == 0 ? parsed : 0;
}

bool RecordingKeyCache::remember(const std::string& recording, std::optional<long long> frequency, std::optional<long long> user_code, long long key, std::optional<Stamp> stamp,
                                 const std::optional<json>& context, const std::string& metadata_path) {
    if (key <= 0 || !stamp || !frequency || *frequency <= 0 || (user_code && (*user_code < 0 || *user_code > 511))) return false;
    auto current = [&] {
        const auto actual = file_stamp(recording);
        if (!actual || *actual != *stamp) return false;
        if (!context) return true;
        const auto edu = metadata_path.empty() ? std::nullopt : file_stamp(metadata_path);
        const json expected = edu ? json::array({edu->first, edu->second}) : json(nullptr);
        const auto recorded = context->find("edu");
        return recorded != context->end() && *recorded == expected;
    };
    if (!current()) return false;
    char text[16];
    if (!t98_key_format(key, text)) return false;
    json row = {{"stamp", json::array({stamp->first, stamp->second})}, {"frequency", *frequency}, {"uc", user_code ? json(*user_code) : json(nullptr)}, {"key", std::string(text)}};
    if (context) row["context"] = *context;
    json updated = records_;
    updated[identity(recording)] = row;
    const fs::path target = P(path_);
    std::error_code ec;
    fs::create_directories(target.parent_path(), ec);
    const fs::path staged = target.parent_path() / (target.filename().u8string() + ".t98tmp");
    {
        std::ofstream out(staged, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out << json{{"version", 2}, {"records", updated}}.dump();
        if (!out) { out.close(); fs::remove(staged, ec); return false; }
    }
    if (!current()) { fs::remove(staged, ec); return false; }   // the recording changed while it was written
    fs::rename(staged, target, ec);
    if (ec) { fs::remove(target, ec); ec.clear(); fs::rename(staged, target, ec); }
    if (ec) { fs::remove(staged, ec); return false; }
    records_ = updated;
    return true;
}

}  // namespace keytool
}  // namespace t98
