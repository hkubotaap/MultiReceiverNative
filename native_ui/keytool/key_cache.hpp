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
// core/secret/recording_keys.py in C++: the keys that were verified for one unchanged recording (recording_keys.json, version 1 / 2): size and modification time of the recording, its
// frequency and user code and the analysis context (the stamp of its edu file, the manual binding) must all be the same, else the key is not reused. tests/test_keytool_keys_native.py.
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <utility>

#include "json.hpp"

namespace t98 {
namespace keytool {

using Stamp = std::pair<std::int64_t, std::int64_t>;   // (size, mtime_ns)
std::optional<Stamp> file_stamp(const std::string& path);   // nullopt when the file is missing

class RecordingKeyCache {
public:
    explicit RecordingKeyCache(std::string path);   // <data>\recording_keys.json
    // the cached key of the recording, or 0 (nothing cached, the recording or its edu changed, another CH / UC / context)
    long long lookup(const std::string& recording, std::optional<long long> frequency, std::optional<long long> user_code, std::optional<Stamp> stamp,
                     const std::optional<nlohmann::ordered_json>& context, const std::string& metadata_path) const;
    // store a verified key (RecordingKeyCache.remember): only for the same unchanged recording, atomically; false when it was not stored
    bool remember(const std::string& recording, std::optional<long long> frequency, std::optional<long long> user_code, long long key, std::optional<Stamp> stamp,
                  const std::optional<nlohmann::ordered_json>& context, const std::string& metadata_path);
    // the key of the context the tool asks with: {analysis: 2, edu: [size, mtime]|null, binding: the manual key}
    static nlohmann::ordered_json context_for(const std::string& edu_path, long long binding);
    std::string identity(const std::string& recording) const;   // normcase(relpath(abspath(recording), the cache's folder))
private:
    std::string path_;
    nlohmann::ordered_json records_ = nlohmann::ordered_json::object();
};

}  // namespace keytool
}  // namespace t98
