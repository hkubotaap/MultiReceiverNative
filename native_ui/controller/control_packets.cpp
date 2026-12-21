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
#include "control_packets.hpp"

#include <cfloat>
#include <cmath>
#include <cstring>

namespace t98 {
using nlohmann::json;

namespace {

constexpr std::uint16_t kVersion = 1;
enum : std::uint16_t { Squelch = 6, Gain = 7, CorrectIq = 11, HackrfGain = 10, FreqAuto = 12, Band = 13, IqCapture = 14, AutoGain = 15,
                       CallChannels = 16, EyeChannels = 17 };

void u8(std::string& s, unsigned v) { s.push_back(static_cast<char>(v & 255)); }
void u16(std::string& s, unsigned v) { u8(s, v); u8(s, v >> 8); }
void u32(std::string& s, std::uint32_t v) { u16(s, v & 0xFFFF); u16(s, v >> 16); }
bool f32(std::string& s, double v) {   // struct "f": a finite double beyond the float range raises
    if (std::isfinite(v) && std::fabs(v) > FLT_MAX) return false;
    const float f = static_cast<float>(v);
    std::uint32_t bits;
    std::memcpy(&bits, &f, 4);
    u32(s, bits);
    return true;
}
void f64(std::string& s, double v) {
    std::uint64_t bits;
    std::memcpy(&bits, &v, 8);
    u32(s, static_cast<std::uint32_t>(bits));
    u32(s, static_cast<std::uint32_t>(bits >> 32));
}
std::string header(std::uint16_t type) { std::string s; u16(s, kVersion); u16(s, type); return s; }

bool valid_step(double v, double maximum, double step) { return std::isfinite(v) && v >= 0 && v <= maximum && std::fmod(v, step) == 0.0; }

}  // namespace

Packet encode_squelch(double threshold_db) {
    std::string s = header(Squelch);
    if (!f32(s, threshold_db)) return std::nullopt;
    return s;
}

Packet encode_gain(bool automatic, double gain_db, bool hardware_agc) {
    std::string s = header(Gain);
    u8(s, !automatic ? 0 : hardware_agc ? 1 : 2);
    if (!f32(s, gain_db)) return std::nullopt;
    return s;
}

Packet encode_hackrf_gain(bool automatic, double lna, double vga, bool amp) {
    if (!valid_step(lna, 40, 8) || !valid_step(vga, 62, 2)) return std::nullopt;
    std::string s = header(HackrfGain);
    u8(s, automatic);
    u8(s, static_cast<unsigned>(lna));
    u8(s, static_cast<unsigned>(vga));
    u8(s, amp);
    return s;
}

Packet encode_correct_iq(bool enabled) { std::string s = header(CorrectIq); u8(s, enabled); return s; }
Packet encode_freq_auto(bool enabled) { std::string s = header(FreqAuto); u8(s, enabled); return s; }

Packet encode_auto_gain(bool call_hold, double max_gain_db) {
    if (!std::isfinite(max_gain_db) || max_gain_db < 0) return std::nullopt;
    std::string s = header(AutoGain);
    u8(s, call_hold);
    if (!f32(s, max_gain_db)) return std::nullopt;
    return s;
}

Packet encode_call_channels(const std::vector<double>& frequencies, bool only) {
    std::vector<std::uint32_t> values;
    for (double f : frequencies) {
        if (!std::isfinite(f)) return std::nullopt;
        const double rounded = std::nearbyint(f);   // round-half-even, as Python's round()
        if (!(rounded > 0 && rounded <= 4294967295.0)) return std::nullopt;
        values.push_back(static_cast<std::uint32_t>(rounded));
    }
    if (values.size() > 0xFFFF) return std::nullopt;
    std::string s = header(CallChannels);
    u8(s, only);
    u16(s, static_cast<unsigned>(values.size()));
    for (std::uint32_t v : values) u32(s, v);
    return s;
}

Packet encode_eye_channels(const std::vector<double>& channels, bool include_idle) {
    std::vector<unsigned> values;
    for (double c : channels) {
        if (!std::isfinite(c)) return std::nullopt;
        const double truncated = std::trunc(c);
        if (truncated < 0 || truncated > 0xFFFF) return std::nullopt;
        values.push_back(static_cast<unsigned>(truncated));
    }
    if (values.size() > 0xFFFF) return std::nullopt;
    std::string s = header(EyeChannels);
    u8(s, include_idle);
    u16(s, static_cast<unsigned>(values.size()));
    for (unsigned v : values) u16(s, v);
    return s;
}

Packet encode_band(double center_hz, long long num_channels) {
    if (!(std::isfinite(center_hz) && center_hz > 0) || num_channels < 1 || num_channels > 0xFFFF) return std::nullopt;
    std::string s = header(Band);
    f64(s, center_hz);
    u16(s, static_cast<unsigned>(num_channels));
    return s;
}

Packet encode_iq_capture(double seconds, const std::string& path) {
    if (!(std::isfinite(seconds) && seconds > 0 && seconds <= 3600) || path.empty() || path.size() > 0xFFFF) return std::nullopt;
    std::string s = header(IqCapture);
    f64(s, seconds);
    u16(s, static_cast<unsigned>(path.size()));
    return s + path;
}

Packet encode_control(const json& c) {
    if (!c.is_object() || !c.contains("type") || !c["type"].is_string()) return std::nullopt;
    const std::string type = c["type"];
    auto number = [&](const char* key, double& out) {
        const auto it = c.find(key);
        if (it == c.end() || !it->is_number()) return false;
        out = it->get<double>();
        return true;
    };
    auto flag = [&](const char* key, bool& out) {   // Python's isinstance(x, bool)
        const auto it = c.find(key);
        if (it == c.end() || !it->is_boolean()) return false;
        out = it->get<bool>();
        return true;
    };
    auto list = [&](const char* key, std::vector<double>& out) {
        const auto it = c.find(key);
        if (it == c.end() || !it->is_array()) return false;
        for (const auto& item : *it) {
            if (!item.is_number()) return false;
            out.push_back(item.get<double>());
        }
        return true;
    };
    double a = 0, b = 0, d = 0;
    bool x = false, y = false;
    std::vector<double> items;
    if (type == "squelch") return number("threshold_db", a) ? encode_squelch(a) : std::nullopt;
    if (type == "gain") return flag("auto", x) && number("gain_db", a) && flag("hardware_agc", y) ? encode_gain(x, a, y) : std::nullopt;
    if (type == "hackrf_gain") return flag("auto", x) && number("lna", a) && number("vga", b) && flag("amp", y) ? encode_hackrf_gain(x, a, b, y) : std::nullopt;
    if (type == "correct_iq") return flag("enabled", x) ? encode_correct_iq(x) : std::nullopt;
    if (type == "freq_auto") return flag("enabled", x) ? encode_freq_auto(x) : std::nullopt;
    if (type == "auto_gain") return flag("call_hold", x) && number("max_gain_db", a) ? encode_auto_gain(x, a) : std::nullopt;
    if (type == "call_channels") return list("frequencies", items) && flag("only", x) ? encode_call_channels(items, x) : std::nullopt;
    if (type == "eye_channels") return list("channels", items) && flag("include_idle", x) ? encode_eye_channels(items, x) : std::nullopt;
    if (type == "band") {   // int(num_channels) truncates
        if (!number("center_hz", a) || !number("num_channels", d) || !std::isfinite(d)) return std::nullopt;
        return encode_band(a, static_cast<long long>(std::trunc(d)));
    }
    if (type == "iq_capture") return number("seconds", a) && c.contains("path") && c["path"].is_string() ? encode_iq_capture(a, c["path"]) : std::nullopt;
    return std::nullopt;
}

}  // namespace t98
