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
#include "preferences.hpp"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <thread>

#include "start_args.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace fs = std::filesystem;
using nlohmann::json;

std::string python_str(const json& v) {
    if (v.is_string()) return v.get<std::string>();
    if (v.is_boolean()) return v.get<bool>() ? "True" : "False";
    if (v.is_null()) return "None";
    if (v.is_number_integer()) return v.is_number_unsigned() ? std::to_string(v.get<std::uint64_t>()) : std::to_string(v.get<std::int64_t>());
    if (v.is_number_float()) return python_float_repr(v.get<double>());
    return v.dump();
}

namespace {

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

bool is_path_preference(const std::string& name) { return name == "profile_path"; }

std::string normalized(const fs::path& p) {
    std::string s = U(p.lexically_normal().make_preferred());
    while (s.size() > 3 && (s.back() == '\\' || s.back() == '/')) s.pop_back();
    return s;
}

}  // namespace

Preferences::Preferences(const std::string& path, const std::string& distribution_root, bool memory)
    : path_(path), root_(distribution_root), memory_(memory), values_(json::object()) {
    if (!memory_) values_ = load();
}

json Preferences::load() const {
    try {
        std::ifstream in(P(path_), std::ios::binary);
        if (!in) return json::object();
        const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        json v = json::parse(text);
        return v.is_object() ? v : json::object();
    } catch (...) {
        return json::object();
    }
}

json Preferences::get(const std::string& name, const json& fallback) const {
    json value;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        value = values_.contains(name) ? values_[name] : fallback;
    }
    if (is_path_preference(name) && value.is_string() && !value.get<std::string>().empty() && !P(value.get<std::string>()).is_absolute())
        value = normalized(P(root_) / P(value.get<std::string>()));
    return value;
}

void Preferences::set(const std::string& name, const json& value) {
    if (memory_) {
        std::lock_guard<std::mutex> lock(mutex_);
        values_[name] = value;
        return;
    }
    std::string text = value.is_boolean() ? (value.get<bool>() ? "true" : "false") : python_str(value);
    if (is_path_preference(name) && !text.empty()) {
        std::error_code error;
        const fs::path resolved = fs::weakly_canonical(P(text), error);
        if (!error) {
            const std::string full = normalized(resolved), base = normalized(P(root_));
            if (full.size() > base.size() && lower(full.substr(0, base.size())) == lower(base) && full[base.size()] == '\\') {
                std::string relative = full.substr(base.size() + 1);
                std::replace(relative.begin(), relative.end(), '\\', '/');
                text = relative;
            }
        }
    }
    std::lock_guard<std::mutex> lock(mutex_);
    values_[name] = text;
    std::string data = values_.dump(1, ' ', false);
    std::string crlf;
    for (char c : data) { if (c == '\n') crlf += '\r'; crlf += c; }
    fs::create_directories(P(path_).parent_path());
    const std::string temporary = fs::path(P(path_)).replace_extension(".tmp").u8string();
    {
        std::ofstream out(P(temporary), std::ios::binary | std::ios::trunc);
        out << crlf;
        if (!out) throw std::runtime_error("設定を保存できませんでした");
    }
    std::error_code error;
    for (int attempt = 0; attempt < 25; ++attempt) {
        fs::rename(P(temporary), P(path_), error);
        if (!error) return;
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    throw std::runtime_error("設定を保存できませんでした: " + error.message());
}

json Preferences::snapshot() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return values_;
}

}  // namespace t98
