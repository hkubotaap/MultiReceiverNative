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
#include "audio_settings.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <stdexcept>
#include <thread>

#include "bands.hpp"
#include "u8fs.hpp"
#include "reception_plan.hpp"
#include "toml.hpp"
extern "C" {
#include "../src/settings_store.h"
}

namespace t98 {
namespace fs = std::filesystem;
using nlohmann::json;

namespace {

const char* const kRoles[] = {"exclude", "mute", "solo", "priority", "notify"};
const char* const kRoleKeys[] = {"excluded_frequencies", "mute_frequencies", "solo_frequencies", "priority_frequencies", "notify_frequencies"};

int role_index(const std::string& r) { for (int i = 0; i < 5; ++i) if (r == kRoles[i]) return i; throw std::runtime_error("unknown role"); }

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

// os.path.abspath: absolute, normalized, backslashes
std::string abspath(const fs::path& p) {
    fs::path a = p.is_absolute() ? p : fs::absolute(p);
    std::string s = U(a.lexically_normal().make_preferred());
    while (s.size() > 3 && (s.back() == '\\' || s.back() == '/')) s.pop_back();
    if (s.size() == 2 && s[1] == ':') s += '\\';
    return s;
}

fs::path expanduser(const std::string& value) {
    if (!value.empty() && value[0] == '~' && (value.size() == 1 || value[1] == '/' || value[1] == '\\')) {
        char* home = nullptr; std::size_t home_size = 0; _dupenv_s(&home, &home_size, "USERPROFILE");
        if (home) return P(std::string(home) + value.substr(1));
    }
    return P(value);
}

std::string distribution_root(const std::string& repo_root) { return abspath(P(abspath(repo_root)).parent_path()); }

bool has_drive(const fs::path& p) { return p.has_root_name(); }

OrderedJson to_ordered(const json& j) { return OrderedJson::parse(j.dump()); }

}  // namespace

std::string resolve_data_dir(const std::string& value, const std::string& repo_root) {
    fs::path directory = expanduser(value.empty() ? "data" : value);
    if (has_drive(directory) && !directory.is_absolute()) throw std::runtime_error("Use a full drive path or a distribution-relative path");
    if (!directory.is_absolute()) directory = P(distribution_root(repo_root)) / directory;
    return abspath(directory);
}

std::string data_dir_setting(const std::string& value, const std::string& repo_root) {
    const fs::path directory = P(resolve_data_dir(value, repo_root)), root = P(distribution_root(repo_root));
    const fs::path relative_lower = P(lower(U(directory))).lexically_relative(P(lower(U(root))));
    if (relative_lower.empty() || *relative_lower.begin() == "..") return U(directory);
    if (relative_lower == ".") return ".";
    std::size_t count = 0;
    for (const auto& part : relative_lower) { (void)part; ++count; }
    std::vector<fs::path> parts(directory.begin(), directory.end());
    fs::path relative;
    for (std::size_t i = parts.size() - count; i < parts.size(); ++i) relative /= parts[i];
    return ".\\" + U(relative.make_preferred());
}

std::string restore_data_dir(const std::string& value, const std::string& repo_root, const std::string& mode) {
    const fs::path directory = expanduser(value.empty() ? "data" : value);
    if (mode != "relative" && mode != "absolute" && directory.is_absolute() && lower(U(directory.filename())) == "data") {
        const std::string parent = lower(U(directory.parent_path().filename()));
        if (parent == lower(U(P(distribution_root(repo_root)).filename())) || parent == "std-t98_grport_win") return resolve_data_dir("data", repo_root);
    }
    return resolve_data_dir(value, repo_root);
}

std::vector<std::int64_t> excluded_frequencies(const OrderedJson& value) {
    std::set<std::int64_t> out;
    if (!value.is_array()) return {};
    for (const auto& item : value) {
        if (item.is_boolean()) continue;
        double d;
        if (item.is_number()) d = item.get<double>();
        else if (item.is_string()) {
            const std::string t = item.get<std::string>();
            char* end = nullptr;
            d = std::strtod(t.c_str(), &end);
            while (end && *end == ' ') ++end;
            if (t.empty() || !end || *end) continue;
        } else continue;
        if (!std::isfinite(d)) continue;
        const auto f = static_cast<std::int64_t>(std::nearbyint(d));
        if (f > 0) out.insert(f);
    }
    return {out.begin(), out.end()};
}

AudioSettingsFile::AudioSettingsFile(const std::string& repo_root, const std::string& record_dir, const std::string& record_dir_mode, const std::string& path) {
    path_ = path.empty() ? U((P(resolve_data_dir("data", repo_root)) / "audio_settings.json").make_preferred()) : path;
    data_dir_ = restore_data_dir(record_dir.empty() ? "data" : record_dir, repo_root, record_dir_mode);
    values_ = read_file();
}

OrderedJson AudioSettingsFile::read_file() const {
    try {
        std::ifstream in(P(path_), std::ios::binary);
        if (!in) return OrderedJson::object();
        const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        OrderedJson value = OrderedJson::parse(text);
        return value.is_object() ? value : OrderedJson::object();
    } catch (...) {
        return OrderedJson::object();
    }
}

int AudioSettingsFile::volume() const {
    double v = 1;
    int percent = 100;
    if (values_.contains("volume")) {
        const auto& value = values_["volume"];
        bool ok = true;
        if (value.is_boolean()) v = value.get<bool>() ? 1 : 0;
        else if (value.is_number()) v = value.get<double>();
        else if (value.is_string()) { char* end = nullptr; const std::string t = value.get<std::string>(); v = std::strtod(t.c_str(), &end); ok = !t.empty() && !*end; }
        else ok = false;
        percent = ok && std::isfinite(v * 100) ? static_cast<int>(std::nearbyint(v * 100)) : 100;
    }
    return std::min(std::max(percent, 0), 200);
}

bool AudioSettingsFile::voice_output() const {
    if (!values_.contains("voice_output")) return true;
    const auto& v = values_["voice_output"];
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_null()) return false;
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}

std::set<std::int64_t> AudioSettingsFile::role(const std::string& name) const {
    const char* key = kRoleKeys[role_index(name)];
    const auto list = excluded_frequencies(values_.contains(key) ? values_[key] : OrderedJson::array());
    return {list.begin(), list.end()};
}

void AudioSettingsFile::reload() {
    const OrderedJson values = read_file();
    if (!values.empty() || !fs::exists(P(path_))) values_ = values;
}

void AudioSettingsFile::update(const OrderedJson& changes, const std::vector<std::string>& remove) {
    OrderedJson values = read_file();
    for (const auto& [key, value] : changes.items()) values[key] = value;
    for (const auto& key : remove) values.erase(key);
    const fs::path path = P(path_);
    fs::create_directories(path.parent_path());
    const std::string temporary = path_ + ".tmp";
    const auto data = values.dump();
    // Retry writes as well as replacement: readers can briefly hold either file.
    const auto result = t98s_save(path.c_str(), P(temporary).c_str(), data.data(), data.size(),
                                  T98S_RETRY_ALL, 25, 20);
    if (result.error) throw std::runtime_error("設定を保存できませんでした: " +
        std::error_code(result.error, std::system_category()).message());
    values_ = values;
}

bool AudioSettingsFile::set_role(const std::vector<std::int64_t>& frequencies, const std::string& role_name, bool enabled) {
    values_ = read_file();
    std::set<std::int64_t> roles[5];
    for (int i = 0; i < 5; ++i) roles[i] = role(kRoles[i]);
    static const std::map<std::string, std::vector<std::string>> conflicts = {
        {"exclude", {"mute", "solo", "priority", "notify"}}, {"mute", {"exclude", "solo", "priority"}}, {"solo", {"exclude", "mute"}},
        {"priority", {"exclude", "mute"}}, {"notify", {"exclude"}}};
    const int index = role_index(role_name);
    std::vector<std::int64_t> changed;
    for (auto f : frequencies) if ((roles[index].count(f) > 0) != enabled) changed.push_back(f);
    for (auto f : changed) {
        if (!enabled) { roles[index].erase(f); continue; }
        roles[index].insert(f);
        for (const auto& other : conflicts.at(role_name)) roles[role_index(other)].erase(f);
    }
    if (!changed.empty()) {
        OrderedJson changes = OrderedJson::object();
        for (int i = 0; i < 5; ++i) changes[kRoleKeys[i]] = std::vector<std::int64_t>(roles[i].begin(), roles[i].end());
        update(changes);
    }
    return !changed.empty();
}

void AudioSettingsFile::clear_role(const std::string& role_name) {
    OrderedJson changes = OrderedJson::object();
    changes[kRoleKeys[role_index(role_name)]] = OrderedJson::array();
    update(changes);
}

void AudioSettingsFile::configure_backend(const std::string& profile, const std::string& band_key, const std::string& custom_bands) {
    const auto bands = load_bands(custom_bands);
    json config = default_config();
    json plan = parse_reception(nullptr);
    if (!profile.empty()) {
        std::ifstream in(P(profile), std::ios::binary);
        if (!in) throw std::runtime_error("Config file not found: " + profile);
        json document;
        std::string error;
        if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error)) throw std::runtime_error(error);
        config = config_from_toml(document);
        try { plan = parse_reception(document.contains("reception") ? document["reception"] : json(nullptr)); } catch (const std::exception&) {}   // load_or_default
    }
    const Band* band = band_key.empty() ? nullptr : find_band(bands, band_key);
    if (band) config = apply_band(config, *band);
    const Band* resolved_band = band ? band : band_for_raster(bands, config["sdr"]["center_freq"].get<double>(), config["channelizer"]["channel_spacing"].get<int>(), config["channelizer"]["num_channels"].get<int>());
    const int n = config["channelizer"]["num_channels"].get<int>();
    const double centre = config["sdr"]["center_freq"].get<double>() + config["sdr"]["freq_offset"].get<double>();
    const double spacing = config["channelizer"]["channel_spacing"].get<double>();
    OrderedJson frequencies = OrderedJson::object(), codecs = OrderedJson::object();
    for (int i = 0; i < n; ++i) {
        const double raw = centre + (i - n / 2) * spacing;
        const auto hz = static_cast<std::int64_t>(std::nearbyint(raw));
        frequencies[std::to_string(i + 1)] = hz;
        codecs[std::to_string(i + 1)] = resolve_reception(plan, resolved_band, static_cast<double>(hz), bands).codec;
    }
    OrderedJson changes = OrderedJson::object();
    changes["frequencies"] = frequencies;
    changes["channel_codecs"] = codecs;
    update(changes);
}

}  // namespace t98
