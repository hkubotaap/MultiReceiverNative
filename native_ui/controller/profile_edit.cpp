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
#include "profile_edit.hpp"

#include <cmath>
#include <stdexcept>

#include "preferences.hpp"
#include "start_args.hpp"
#include "u8fs.hpp"

extern "C" {
#include "../src/settings_toml.h"
}

namespace t98 {
using nlohmann::json;

namespace {

std::wstring wide(const std::string& utf8) { return P(utf8).wstring(); }

// Python repr() of a str
std::string python_repr_text(const std::string& s) {
    const bool has_single = s.find('\'') != std::string::npos, has_double = s.find('"') != std::string::npos;
    const char quote = (has_single && !has_double) ? '"' : '\'';
    std::string out(1, quote);
    for (unsigned char c : s) {
        if (c == static_cast<unsigned char>(quote) || c == '\\') { out += '\\'; out += static_cast<char>(c); }
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\t') out += "\\t";
        else if (c < 0x20 || c == 0x7f) { char buf[8]; std::snprintf(buf, sizeof buf, "\\x%02x", c); out += buf; }
        else out += static_cast<char>(c);   // printable and non-ASCII text stays
    }
    return out + quote;
}

}  // namespace

std::string format_toml_scalar(const json& v) {
    if (v.is_boolean()) return v.get<bool>() ? "true" : "false";
    if (v.is_number_float()) {
        const double d = v.get<double>();
        if (std::isfinite(d) && d == std::floor(d) && std::fabs(d) < 9e18) return std::to_string(static_cast<long long>(d));
        return python_float_repr(d);
    }
    if (v.is_string()) return python_repr_text(v.get<std::string>());
    return python_str(v);
}

void edit_profile(const std::string& path, const std::vector<ProfileEdit>& edits) {
    std::vector<std::string> formatted;
    std::vector<T98TomlEdit> raw;
    formatted.reserve(edits.size());
    for (const auto& e : edits) formatted.push_back(e.value.is_null() ? "" : format_toml_scalar(e.value));
    for (std::size_t i = 0; i < edits.size(); ++i)
        raw.push_back({edits[i].section.c_str(), edits[i].key.c_str(), edits[i].value.is_null() ? nullptr : formatted[i].c_str()});
    int stage = 0;
    const long code = t98_toml_edit_file(wide(path).c_str(), raw.data(), raw.size(), 1 /* CRLF, as text mode on Windows */, &stage);
    if (code == -1) throw std::runtime_error("the profile is not UTF-8");
    if (code != 0) throw std::runtime_error(std::string(stage == 1 ? "cannot read the profile: " : "cannot write the profile: ") + std::to_string(code));
}

void write_squelch_threshold(const std::string& path, const json& value) { edit_profile(path, {{"demod", "squelch_threshold", value}}); }

void write_gain_settings(const std::string& path, bool auto_gain, double tuner_gain, const json& hackrf, const json& hardware_agc) {
    std::vector<ProfileEdit> edits = {{"sdr", "auto_gain", auto_gain}, {"sdr", "tuner_gain", tuner_gain}};
    if (!hackrf.is_null()) {
        edits.push_back({"sdr", "lna_gain", hackrf["lna"].get<std::int64_t>()});
        edits.push_back({"sdr", "vga_gain", hackrf["vga"].get<std::int64_t>()});
        edits.push_back({"sdr", "amp", hackrf["amp"].get<bool>()});
        edits.push_back({"sdr", "agc", false});
    } else if (!hardware_agc.is_null()) {
        edits.push_back({"sdr", "agc", hardware_agc.get<bool>()});
    }
    edit_profile(path, edits);
}

}  // namespace t98
