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
#include "profile_files.hpp"

#include <algorithm>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "profile_edit.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace profile_files {
namespace fs = std::filesystem;
namespace {

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

std::vector<std::string> split_args(const std::string& device_args) {
    std::vector<std::string> parts;
    std::size_t start = 0;
    while (true) {
        const auto comma = device_args.find(',', start);
        const std::string part = strip(device_args.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
        if (!part.empty()) parts.push_back(part);
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return parts;
}

// shutil.copy2: the contents and the modification time
void copy2(const fs::path& from, const fs::path& to) {
    std::error_code ec;
    fs::copy_file(from, to, fs::copy_options::overwrite_existing, ec);
    if (ec) throw std::runtime_error("cannot copy " + U(from) + ": " + ec.message());
    const auto time = fs::last_write_time(from, ec);
    if (!ec) fs::last_write_time(to, time, ec);
}

fs::path directory_path(const std::string& directory) { return P(directory); }

}  // namespace

std::vector<DevicePreset> list_device_presets(const std::string& devices_dir) {
    std::vector<DevicePreset> presets;
    std::error_code ec;
    if (!fs::is_directory(P(devices_dir), ec)) return presets;
    std::vector<fs::path> paths;
    for (fs::directory_iterator it(P(devices_dir), ec), end; !ec && it != end; it.increment(ec))
        if (it->path().extension() == ".toml") paths.push_back(it->path());
    auto key = [](const fs::path& p) { std::string t = U(p.filename()); for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return t; };   // Windows paths compare without case
    std::sort(paths.begin(), paths.end(), [&](const fs::path& a, const fs::path& b) { return key(a) < key(b); });
    for (const auto& path : paths) {
        std::vector<std::string> comments;
        std::ifstream in(path, std::ios::binary);
        std::string line;
        bool unreadable = !in;
        while (!unreadable && std::getline(in, line)) {
            const std::string stripped = strip(line);
            if (stripped.empty()) { if (!comments.empty()) break; continue; }
            if (stripped[0] == '#') {
                std::size_t at = 0;
                while (at < stripped.size() && stripped[at] == '#') ++at;
                comments.push_back(strip(stripped.substr(at)));
                continue;
            }
            break;   // the first TOML content line ends the header
        }
        std::string name = U(path.stem()), description;
        if (!unreadable && !comments.empty()) {
            name = comments[0];
            for (std::size_t i = 1; i < comments.size(); ++i) description += (i > 1 ? " " : "") + comments[i];
        }
        presets.push_back({U(path), name, description});
    }
    return presets;
}

std::optional<std::string> device_serial(const std::string& device_args) {
    for (const auto& part : split_args(device_args)) {
        const auto eq = part.find('=');
        if (eq == std::string::npos) continue;
        if (strip(part.substr(0, eq)) == "serial" && !strip(part.substr(eq + 1)).empty()) return strip(part.substr(eq + 1));
    }
    return std::nullopt;
}

nlohmann::json with_serial(const std::string& device_args, const std::optional<std::string>& serial) {
    std::vector<std::string> parts;
    for (const auto& part : split_args(device_args)) {
        const auto eq = part.find('=');
        if ((eq == std::string::npos ? part : strip(part.substr(0, eq))) != "serial") parts.push_back(part);
    }
    if (serial && !serial->empty()) parts.push_back("serial=" + *serial);
    std::string joined;
    for (std::size_t i = 0; i < parts.size(); ++i) joined += (i ? "," : "") + parts[i];
    return joined.empty() ? nlohmann::json(nullptr) : nlohmann::json(joined);
}

std::string name_error(const std::string& original, const std::string& directory) {
    const std::string name = strip(original);
    if (name.empty()) return "名前を入力してください。";
    for (unsigned char c : name)
        if (std::string("<>:\"/\\|?*").find(static_cast<char>(c)) != std::string::npos || c < 32) return "次の文字は使えません: < > : \" / \\ | ? *";
    if (name == "." || name == "..") return "次の文字は使えません: < > : \" / \\ | ? *";
    std::error_code ec;
    if (fs::exists(directory_path(directory) / (name + ".toml"), ec)) return "「" + name + "」という名前のプロファイルは既にあります。";
    return {};
}

bool is_managed(const std::string& profile, const std::string& directory) {
    std::error_code ec;
    const fs::path parent = fs::weakly_canonical(P(profile), ec).parent_path();
    const fs::path dir = fs::weakly_canonical(directory_path(directory), ec);
    return !parent.empty() && fs::equivalent(parent, dir, ec) && !ec;
}

std::string create(const std::string& template_path, const std::string& name, const std::string& directory) {
    std::error_code ec;
    fs::create_directories(directory_path(directory), ec);
    const fs::path dest = directory_path(directory) / (name + ".toml");
    if (fs::exists(dest, ec)) throw std::runtime_error("exists: " + U(dest));
    copy2(P(template_path), dest);
    return U(dest);
}

std::string rename(const std::string& profile, const std::string& new_name, const std::string& directory) {
    const std::string error = name_error(new_name, directory);
    if (!error.empty()) throw std::runtime_error(error);
    const fs::path source = P(profile);
    fs::path dest = source;
    dest.replace_filename(strip(new_name) + ".toml");
    std::error_code ec;
    fs::rename(source, dest, ec);
    if (ec) throw std::runtime_error("cannot rename " + profile + ": " + ec.message());
    return U(dest);
}

std::string duplicate(const std::string& profile, const std::string& new_name, const std::string& directory) {
    const std::string error = name_error(new_name, directory);
    if (!error.empty()) throw std::runtime_error(error);
    std::error_code ec;
    fs::create_directories(directory_path(directory), ec);
    const fs::path dest = directory_path(directory) / (strip(new_name) + ".toml");
    copy2(P(profile), dest);
    return U(dest);
}

std::string remove(const std::string& profile, const std::string& directory) {
    const fs::path trash = directory_path(directory) / ".deleted";
    std::error_code ec;
    fs::create_directories(trash, ec);
    const fs::path source = P(profile);
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char stamp[32];
    std::strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", &local);
    const fs::path dest = trash / (U(source.stem()) + "-" + stamp + ".toml");
    fs::rename(source, dest, ec);
    if (ec) {   // shutil.move: copy and delete across volumes
        copy2(source, dest);
        fs::remove(source, ec);
    }
    return U(dest);
}

void assign_device(const std::string& profile, const std::optional<std::string>& serial) {
    std::ifstream in(P(profile), std::ios::binary);
    if (!in) throw std::runtime_error("cannot read " + profile);
    nlohmann::json document;
    std::string error;
    std::string current;
    if (parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error) && document.contains("sdr") && document["sdr"].is_object() &&
        document["sdr"].contains("device_args") && document["sdr"]["device_args"].is_string())
        current = document["sdr"]["device_args"].get<std::string>();
    edit_profile(profile, {{"sdr", "device_args", with_serial(current, serial)}});
}

}  // namespace profile_files
}  // namespace t98
