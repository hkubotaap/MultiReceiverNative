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
#include "sdr_detect.hpp"

#include <windows.h>

#include <filesystem>
#include <sstream>

#include "u8fs.hpp"

namespace t98 {
namespace fs = std::filesystem;
namespace {
using ListFn = int (*)(int, char*, int);
using LoadFn = int (*)(int, const char*);
}  // namespace

DetectResult detect_sdrs(const std::string& app_root) {
    DetectResult result;
    const fs::path dll = P(app_root) / "core" / "rf" / "sdrio" / "sdrio.dll";
    std::error_code ec;
    if (!fs::exists(dll, ec)) {
        result.loaded = false;
        result.error = "The SDR device layer cannot be loaded: " + U(dll) + " is missing; build it with " + U(dll.parent_path() / "build_sdrio.bat");
        return result;
    }
    const fs::path vendor = P(app_root).parent_path() / "python" / "Library" / "bin";   // librtlsdr / libhackrf and their libusb
    if (fs::is_directory(vendor, ec)) AddDllDirectory(vendor.c_str());
    HMODULE lib = LoadLibraryExW(dll.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS | LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_USER_DIRS);
    if (!lib) {
        result.loaded = false;
        result.error = "The SDR device layer cannot be loaded: [WinError " + std::to_string(GetLastError()) + "] " + U(dll);
        return result;
    }
    const auto sdr_load = reinterpret_cast<LoadFn>(GetProcAddress(lib, "sdr_load"));
    const auto sdr_list = reinterpret_cast<ListFn>(GetProcAddress(lib, "sdr_list"));
    if (!sdr_load || !sdr_list) {
        result.loaded = false;
        result.error = "The SDR device layer cannot be loaded: sdr_list is missing in " + U(dll);
        return result;
    }
    const struct { const char* driver; int kind; const wchar_t* library; } drivers[] = {{"rtlsdr", 0, L"rtlsdr.dll"}, {"hackrf", 1, L"hackrf-0.dll"}};
    for (const auto& d : drivers) {
        const fs::path candidate = vendor / d.library;
        if (!fs::exists(candidate, ec)) continue;
        if (!LoadLibraryExW(candidate.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS | LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_USER_DIRS)) continue;   // resolves libusb and friends
        if (sdr_load(d.kind, U(candidate).c_str()) != 0) continue;
        char buffer[8192] = {0};
        if (sdr_list(d.kind, buffer, sizeof buffer) <= 0) continue;
        std::istringstream lines(buffer);
        std::string line;
        while (std::getline(lines, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            const auto first = line.find('\t');
            if (first == std::string::npos) continue;
            const auto second = line.find('\t', first + 1);
            const std::string rest = line.substr(first + 1);
            DetectedUnit unit;
            unit.driver = d.driver;
            unit.serial = second == std::string::npos ? rest : line.substr(first + 1, second - first - 1);
            unit.label = second == std::string::npos ? "" : line.substr(second + 1);
            result.devices.push_back(unit);
        }
    }
    return result;
}

}  // namespace t98
