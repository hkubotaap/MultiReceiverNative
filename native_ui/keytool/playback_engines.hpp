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
#include <functional>
#include <optional>
#include <string>
#include <vector>
#include <cstdint>
#include "json.hpp"
namespace t98::keytool {
struct PlaybackEngines {
    std::string ambe="inherit",ralcwi="inherit";
    void restore(const nlohmann::ordered_json& config);
    void save(nlohmann::ordered_json& config) const;
    nlohmann::ordered_json apply(nlohmann::ordered_json options) const;
};
bool engine_worker_required(const std::string& codec,const nlohmann::ordered_json& options);
// A cancellable per-render process and job own all selected-engine workers.
void render_engine_worker(const std::string& root,const std::string& raw,const std::string& edu,
    long long key,const nlohmann::ordered_json& options,std::optional<bool> secret,
    const std::function<bool()>& current,const std::function<void(std::vector<int16_t>)>& emit);
}
