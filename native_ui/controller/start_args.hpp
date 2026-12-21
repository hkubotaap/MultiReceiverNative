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
// The RF backend's arguments for local, client and server starts: the C++ twin of Controller._start (_config_args, _call_channels, _demod_args,
// _extra_args, the data-reception / DQPSK part) with the pure parts of rf_settings / dqpsk_settings / dqpsk_options. Compared with the
// Python controller by test_controller_start_args.py. Clients supply the temporary profile built from remote metadata.
// Extra arguments overriding the profile's frequency geometry are reported as unsupported.
#pragma once
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {

struct StartError : std::runtime_error {
    bool unsupported;   // true: leave this start to the Python follower; false: a ValueError of the Python code (message in Japanese)
    StartError(const std::string& message, bool unsupported_) : std::runtime_error(message), unsupported(unsupported_) {}
};

struct StartInput {
    nlohmann::json preferences = nlohmann::json::object();   // name -> value as Preferences.get returns it (text, bool, number)
    std::string profile, band, custom_bands;
    double gain = 0, squelch = 0;
    bool auto_gain = true, hardware_agc = false;
    nlohmann::json hackrf = nullptr;                           // null, or {"lna", "vga", "amp"}
    std::vector<std::int64_t> exclude, mute, solo;             // the roles' raster frequencies (Hz)
};

std::vector<std::string> build_backend_args(const StartInput& input);

std::string python_float_repr(double value);                  // str(float)
std::vector<std::string> shlex_split(const std::string& text);   // shlex.split (POSIX); throws std::runtime_error("No closing quotation") etc.

}  // namespace t98
