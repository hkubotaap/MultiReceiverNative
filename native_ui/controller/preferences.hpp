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
// config/settings.json: the C++ twin of core.ui.controller.Preferences. Values are stored as text ("true" / "false" for booleans, Python's
// str() for numbers), the file is written as json.dumps(values, ensure_ascii=False, indent=1, sort_keys=True) with CRLF lines (Windows),
// through a temporary file replaced with retries. Compared byte for byte by test_controller_preferences.py.
#pragma once
#include <mutex>
#include <string>

#include "json.hpp"

namespace t98 {

class Preferences {
public:
    // memory: values live in this object only (mock and tests)
    Preferences(const std::string& path, const std::string& distribution_root, bool memory = false);

    // The stored value (text, or whatever a memory preference was given); `fallback` when absent. profile_path is made absolute against the root.
    nlohmann::json get(const std::string& name, const nlohmann::json& fallback = nullptr) const;
    // Stores str(value) (bool lower-case); profile_path inside the distribution is stored relative with "/". Throws std::runtime_error on a failed write.
    void set(const std::string& name, const nlohmann::json& value);
    nlohmann::json snapshot() const;   // all values, as get() would return them for plain names

private:
    nlohmann::json load() const;
    std::string path_, root_;
    bool memory_;
    nlohmann::json values_;
    mutable std::mutex mutex_;
};

std::string python_str(const nlohmann::json& value);   // str(value) for JSON-able values (float: repr)

}  // namespace t98
