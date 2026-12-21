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
#include "device_calibration.hpp"

#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "u8fs.hpp"

namespace t98 {
namespace calibration {
namespace {

using json = nlohmann::json;
const char* const kKey = "freq_err_ppm";

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

double number_of(const json& v) { return v.is_number() ? v.get<double>() : v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : 0.0; }

// "driver:serial", or "" when either is missing
std::string unit_key(const json& driver, const std::string& serial) {
    std::string d = driver.is_string() ? strip(driver.get<std::string>()) : std::string();
    for (auto& c : d) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    const std::string s = strip(serial);
    return !d.empty() && !s.empty() ? d + ":" + s : std::string();
}

double reference_hz(const json& sdr) { return number_of(sdr["center_freq"]) + number_of(sdr["freq_offset"]); }

json read_store(const std::string& path) {
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return json::object();
    const json data = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), nullptr, false);
    return data.is_object() ? data : json::object();
}

}  // namespace

std::string store_path(const std::string& default_path) {
    const char* override_path = std::getenv("DCR_DEVICE_CALIBRATION");
    if (override_path && *override_path) return override_path;
    return default_path;
}

std::string device_serial(const std::string& device_args) {
    std::size_t start = 0;
    while (start <= device_args.size()) {
        const auto comma = device_args.find(',', start);
        const std::string part = strip(device_args.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
        const auto eq = part.find('=');
        if (eq != std::string::npos) {
            std::string key = strip(part.substr(0, eq));
            for (auto& c : key) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            const std::string value = strip(part.substr(eq + 1));
            if (key == "serial" && !value.empty()) return value;
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return {};
}

void apply_saved_offset(json& sdr, const std::string& default_path) {
    const std::string path = store_path(default_path);
    const double reference = reference_hz(sdr);
    if (path.empty() || reference <= 0) return;
    const std::string key = unit_key(sdr["driver"], device_serial(sdr["device_args"].is_string() ? sdr["device_args"].get<std::string>() : std::string()));
    if (key.empty()) return;
    const json store = read_store(path);
    const auto entry = store.find(key);
    if (entry == store.end() || !entry->is_object() || !entry->contains(kKey)) return;
    const json& ppm = (*entry)[kKey];
    if (!ppm.is_number() || ppm.is_boolean()) return;
    sdr["freq_err_offset"] = ppm.get<double>() * reference / 1e6;
}

std::optional<double> saved_offset_hz(const json& sdr, const std::string& default_path) {
    const std::string path = store_path(default_path);
    const double reference = reference_hz(sdr);
    if (path.empty() || reference <= 0) return std::nullopt;
    const std::string key = unit_key(sdr["driver"], device_serial(sdr["device_args"].is_string() ? sdr["device_args"].get<std::string>() : std::string()));
    if (key.empty()) return std::nullopt;
    const json store = read_store(path);
    const auto entry = store.find(key);
    if (entry == store.end() || !entry->is_object() || !entry->contains(kKey) || !(*entry)[kKey].is_number()) return std::nullopt;
    return (*entry)[kKey].get<double>() * reference / 1e6;
}

bool save_offset_hz(const json& sdr, const json& hz, const std::string& default_path) {
    const double reference = reference_hz(sdr);
    if (reference <= 0) return false;
    const std::string key = unit_key(sdr["driver"], device_serial(sdr["device_args"].is_string() ? sdr["device_args"].get<std::string>() : std::string()));
    const std::string path = store_path(default_path);
    if (key.empty() || path.empty()) return false;
    json data = read_store(path);
    if (hz.is_null()) data.erase(key);
    else {
        const double ppm = std::strtod([&] { char b[64]; std::snprintf(b, sizeof b, "%.6f", hz.get<double>() / reference * 1e6); return std::string(b); }().c_str(), nullptr);
        data[key] = json{{kKey, ppm}};
    }
    std::error_code ec;
    const std::filesystem::path target = P(path);
    std::filesystem::create_directories(target.parent_path(), ec);
    const std::filesystem::path temporary = target.parent_path() / (target.filename().string() + ".tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        const std::string text = data.dump(2) + "\n";   // sorted keys: nlohmann::json keeps objects ordered by key
        out.write(text.data(), static_cast<std::streamsize>(text.size()));
        if (!out) return false;
    }
    std::filesystem::rename(temporary, target, ec);
    if (ec) { std::filesystem::remove(temporary, ec); return false; }
    return true;
}

}  // namespace calibration
}  // namespace t98
