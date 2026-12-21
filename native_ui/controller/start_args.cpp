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
#include "start_args.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <set>

#include "bands.hpp"
#include "u8fs.hpp"
#include "reception_plan.hpp"
#include "toml.hpp"

namespace t98 {
using nlohmann::json;

std::string python_float_repr(double v) {
    if (std::isnan(v)) return "nan";
    if (std::isinf(v)) return v < 0 ? "-inf" : "inf";
    if (v == 0) return std::signbit(v) ? "-0.0" : "0.0";
    char buf[64];
    int precision = 1;
    for (; precision <= 17; ++precision) {
        std::snprintf(buf, sizeof buf, "%.*e", precision - 1, v);
        if (std::strtod(buf, nullptr) == v) break;
    }
    // buf = d.ddde[+-]XX: rebuild as repr does (exponent form below 1e-4 or from 1e16)
    std::string s = buf;
    const bool negative = s[0] == '-';
    if (negative) s.erase(0, 1);
    const auto e = s.find('e');
    int exponent = std::atoi(s.c_str() + e + 1);
    std::string digits = s.substr(0, e);
    digits.erase(std::remove(digits.begin(), digits.end(), '.'), digits.end());
    std::string out;
    if (exponent < -4 || exponent >= 16) {
        out = digits.substr(0, 1);
        if (digits.size() > 1) out += "." + digits.substr(1);
        char tail[16];
        std::snprintf(tail, sizeof tail, "e%c%02d", exponent < 0 ? '-' : '+', std::abs(exponent));
        out += tail;
    } else if (exponent < 0) {
        out = "0." + std::string(static_cast<std::size_t>(-exponent - 1), '0') + digits;
    } else if (static_cast<int>(digits.size()) <= exponent + 1) {
        out = digits + std::string(static_cast<std::size_t>(exponent + 1) - digits.size(), '0') + ".0";
    } else {
        out = digits.substr(0, static_cast<std::size_t>(exponent) + 1) + "." + digits.substr(static_cast<std::size_t>(exponent) + 1);
    }
    return (negative ? "-" : "") + out;
}

std::vector<std::string> shlex_split(const std::string& s) {
    std::vector<std::string> out;
    std::string token;
    bool in_token = false;
    for (std::size_t i = 0; i < s.size(); ++i) {
        const char c = s[i];
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
            if (in_token) { out.push_back(token); token.clear(); in_token = false; }
        } else if (c == '\\') {
            if (i + 1 >= s.size()) throw std::runtime_error("No escaped character");
            token += s[++i];
            in_token = true;
        } else if (c == '\'') {
            const auto end = s.find('\'', i + 1);
            if (end == std::string::npos) throw std::runtime_error("No closing quotation");
            token += s.substr(i + 1, end - i - 1);
            i = end;
            in_token = true;
        } else if (c == '"') {
            std::size_t k = i + 1;
            for (;; ++k) {
                if (k >= s.size()) throw std::runtime_error("No closing quotation");
                if (s[k] == '"') break;
                if (s[k] == '\\' && k + 1 < s.size() && (s[k + 1] == '"' || s[k + 1] == '\\')) { ++k; token += s[k]; continue; }
                token += s[k];
            }
            i = k;
            in_token = true;
        } else {
            token += c;
            in_token = true;
        }
    }
    if (in_token) out.push_back(token);
    return out;
}

namespace {

std::string strip(const std::string& s) {
    const char* ws = " \t\n\r\f\v";
    const auto a = s.find_first_not_of(ws);
    if (a == std::string::npos) return "";
    return s.substr(a, s.find_last_not_of(ws) - a + 1);
}

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

// str(value) for a preference value
std::string text_of(const json& v) {
    if (v.is_string()) return v.get<std::string>();
    if (v.is_boolean()) return v.get<bool>() ? "True" : "False";
    if (v.is_number_integer()) return std::to_string(v.get<std::int64_t>());
    if (v.is_number_float()) return python_float_repr(v.get<double>());
    return v.dump();
}

json pref(const StartInput& in, const std::string& name, const json& fallback) { return in.preferences.contains(name) ? in.preferences[name] : fallback; }

bool flag_of(const json& v) { return v.is_boolean() ? v.get<bool>() : (lower(text_of(v)) == "true" || lower(text_of(v)) == "1"); }

bool option_flag(const StartInput& in, const char* name) { return lower(text_of(pref(in, name, false))) == "true" || lower(text_of(pref(in, name, false))) == "1"; }

int option_gain_max(const StartInput& in) {
    const json v = pref(in, "gain/max_db", 0);
    std::string t = strip(text_of(v));
    if (t.empty()) return 0;
    std::size_t used = 0;
    try {
        const long long n = std::stoll(t, &used, 10);
        if (used != t.size()) return 0;
        return static_cast<int>(std::min(std::max(n, 0LL), 100LL));
    } catch (...) {
        return 0;
    }
}

double python_float(const std::string& raw, bool& ok) {   // float(str)
    const std::string t = strip(raw);
    ok = false;
    if (t.empty() || t.find_first_of("xX") != std::string::npos) return 0;
    std::string cleaned;
    for (std::size_t i = 0; i < t.size(); ++i) {
        if (t[i] == '_') { if (i == 0 || i + 1 >= t.size() || !std::isdigit(static_cast<unsigned char>(t[i - 1])) || !std::isdigit(static_cast<unsigned char>(t[i + 1]))) return 0; continue; }
        cleaned += t[i];
    }
    char* end = nullptr;
    const double d = std::strtod(cleaned.c_str(), &end);
    if (*end) return 0;
    ok = true;
    return d;
}

std::string python_str_number(const json& v) { return v.is_number_float() ? python_float_repr(v.get<double>()) : v.dump(); }

[[noreturn]] void value_error(const std::string& m) { throw StartError(m, false); }

std::vector<double> parse_dqpsk_frequencies(const std::string& text) {   // dqpsk_options.parse_frequencies (Hz)
    std::vector<double> out;
    std::size_t start = 0;
    const char* message = "対象周波数をMHzで1～8件指定してください（カンマ区切り）。";
    for (;;) {
        const auto comma = text.find(',', start);
        const std::string item = text.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
        if (!strip(item).empty()) {
            bool ok;
            const double mhz = python_float(item, ok);
            if (!ok) value_error(message);
            const double hz = mhz * 1e6;
            if (std::find(out.begin(), out.end(), hz) == out.end()) out.push_back(hz);
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    if (out.empty() || out.size() > 8) value_error(message);
    for (double f : out) if (!std::isfinite(f) || f <= 0) value_error(message);
    return out;
}

bool overrides_geometry(const std::string& token) {
    if (token.compare(0, 2, "--") != 0) return false;
    const std::string name = token.substr(0, token.find('='));
    if (name.size() < 3) return false;
    for (const char* option : {"--sample-rate", "--freq", "--pfb-channels", "--band", "--config"})
        if (std::string(option).compare(0, name.size(), name) == 0) return true;
    return false;
}

}  // namespace

std::vector<std::string> build_backend_args(const StartInput& in) {
    std::vector<std::string> args;
    // RF mode is normalized by the controller; standalone callers also get validation.
    const std::string mode_text = text_of(pref(in, "rf_mode", "local"));
    if (mode_text != "local" && mode_text != "client" && mode_text != "server") {}   // an unknown mode reads as local
    const bool server = mode_text == "server", client = mode_text == "client";
    const bool relay = client && text_of(pref(in, "rf_remote_format", "")) == "frames-v1";
    const std::string format = text_of(pref(in, "rf_iq_format", "cs16"));
    if (server && format != "cs16" && format != "cs8" && format != "cf32" && format != "frames") value_error("Invalid RF IQ format");
    if (server || client) {
        const std::string token = text_of(pref(in, "rf_token", ""));
        if (token.size() < 16 || token.size() > 256) value_error("RF access token must contain 16 to 256 bytes");

    }
    const bool correct_iq = flag_of(pref(in, "correct_iq", true));

    const auto bands = load_bands(in.custom_bands);
    json config = default_config();
    json plan = parse_reception(nullptr);
    if (!in.profile.empty()) {
        std::ifstream file(P(in.profile), std::ios::binary);
        if (!file) throw StartError("cannot open the profile", true);
        json document;
        std::string error;
        if (!parse_toml(std::string((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>()), document, &error)) throw StartError(error, true);
        try {
            config = config_from_toml(document);
            plan = parse_reception(document.contains("reception") ? document["reception"] : json(nullptr));
        } catch (const std::exception& e) {
            throw StartError(e.what(), true);
        }
    }
    std::string band_key = in.band;
    const Band* band = band_key.empty() ? nullptr : find_band(bands, band_key);
    if (band) config = apply_band(config, *band);
    else band_key.clear();

    if (!in.profile.empty()) { args.push_back("--config"); args.push_back(in.profile); }
    if (!in.band.empty()) { args.push_back("--band"); args.push_back(in.band); }
    args.push_back("--gain"); args.push_back(python_float_repr(in.gain));
    args.push_back("--squelch"); args.push_back(python_float_repr(in.squelch));
    args.push_back(in.auto_gain ? "--auto-gain" : "--manual-gain");
    args.push_back(in.hardware_agc ? "--agc" : "--no-agc");
    if (!in.hackrf.is_null()) {
        args.push_back("--lna-gain"); args.push_back(text_of(in.hackrf["lna"]));
        args.push_back("--vga-gain"); args.push_back(text_of(in.hackrf["vga"]));
        args.push_back(in.hackrf["amp"].get<bool>() ? "--amp" : "--no-amp");
    } else {
        if (option_flag(in, "gain/call_hold")) args.push_back("--auto-gain-call-hold");
        if (option_gain_max(in) > 0) { args.push_back("--auto-gain-max"); args.push_back(std::to_string(option_gain_max(in))); }
        std::set<std::int64_t> skipped(in.exclude.begin(), in.exclude.end());
        skipped.insert(in.mute.begin(), in.mute.end());
        std::vector<std::int64_t> frequencies;
        bool only = false;
        if (!in.solo.empty()) {
            only = true;
            for (auto f : std::set<std::int64_t>(in.solo.begin(), in.solo.end())) if (!skipped.count(f)) frequencies.push_back(f);
        } else {
            frequencies.assign(skipped.begin(), skipped.end());
        }
        if (!frequencies.empty() || only) {
            args.push_back(only ? "--auto-gain-call-only" : "--auto-gain-call-ignore");
            std::string joined;
            for (auto f : frequencies) joined += (joined.empty() ? "" : ",") + std::to_string(f);
            args.push_back(joined);
        }
    }
    // _demod_args(demodulates=True, dual=True)
    if (!relay && (!server || format == "frames")) {
        args.push_back("--c-chanbank"); args.push_back("--c-frontend");
        if (option_flag(in, "demod/weak")) args.push_back("--weak-demod");
        if (option_flag(in, "demod/dual")) args.push_back("--dual-demod");
    }

    // data reception (dqpsk_settings.read, the band's switches, backend_args, validate_for)
    const Band* resolve_band = band_key.empty() ? nullptr : find_band(bands, band_key);
    const Resolved reception = resolve_reception(plan, resolve_band, resolve_band && !resolve_band->channels.empty() ? std::optional<double>(static_cast<double>(resolve_band->channels[0].frequency_hz)) : std::nullopt, bands);
    bool enabled = flag_of(pref(in, "dqpsk/enabled", false));
    bool scan = flag_of(pref(in, "dqpsk/scan", false));
    bool save_data = flag_of(pref(in, "dqpsk/save_data", true));
    bool save_iq = flag_of(pref(in, "dqpsk/save_iq", true));
    const json frequencies_raw = pref(in, "dqpsk/frequencies", "351.200"), directory_raw = pref(in, "dqpsk/directory", "data/dqpsk");
    const std::string frequencies = frequencies_raw.is_null() ? "351.200" : text_of(frequencies_raw);
    const std::string directory = directory_raw.is_null() ? "data/dqpsk" : text_of(directory_raw);
    if (reception.dqpsk) { enabled = true; scan = true; }
    save_iq = save_iq && reception.iq_channel;
    std::vector<std::string> extra;
    if (!correct_iq) extra.push_back("--no-correct-iq");
    try {
        const std::vector<std::string> split = shlex_split(text_of(pref(in, "backend_args", "")));
        extra.insert(extra.end(), split.begin(), split.end());
    } catch (const std::exception& e) {
        value_error(std::string("追加引数を読み取れません: ") + e.what());
    }
    for (const auto& token : extra) if (overrides_geometry(token)) throw StartError("extra arguments override the frequency geometry", true);   // the raster (audio settings) would differ too
    std::vector<std::string> data_args;
    if (enabled && !server && !relay) {
        const std::string fixed = strip(frequencies);
        if (!fixed.empty() || !scan) parse_dqpsk_frequencies(frequencies);
        data_args = {"--dqpsk-rtcm", "--dqpsk-frequencies", fixed, "--dqpsk-dir", directory};
        if (scan) data_args.push_back("--dqpsk-scan");
        if (!save_data) data_args.push_back("--dqpsk-no-save");
        else if (!save_iq) data_args.push_back("--dqpsk-no-iq");
        if (!fixed.empty()) {   // validate_for: the fixed frequencies must lie in the SDR band
            const double pfb = config["channelizer"]["pfb_num_channels"].get<double>(), num = config["channelizer"]["num_channels"].get<double>();
            if (pfb < num) value_error("pfb_num_channels (" + python_str_number(config["channelizer"]["pfb_num_channels"]) + ") must be >= num_channels (" + python_str_number(config["channelizer"]["num_channels"]) + ")");
            const double sample_rate = config["sdr"]["sample_rate"].get<double>();
            if (!(sample_rate > 0)) value_error("sample_rate must be positive, got " + python_str_number(config["sdr"]["sample_rate"]));
            const double center = config["sdr"]["center_freq"].get<double>() + config["sdr"]["freq_offset"].get<double>();
            const double rate = pfb * config["channelizer"]["channel_spacing"].get<double>();
            for (double f : parse_dqpsk_frequencies(frequencies))
                if (std::fabs(f - center) + 12000 >= rate / 2) {
                    char text[320];
                    std::snprintf(text, sizeof text, "対象 %.6f MHz はIQ受信範囲外です（中心 %.6f MHz、帯域幅 %.6f MHz）。SDRの中心周波数または対象周波数を変更してください。", f / 1e6, center / 1e6, rate / 1e6);
                    value_error(text);
                }
        }
    }
    args.insert(args.end(), data_args.begin(), data_args.end());
    if (!reception.fsk && !server) args.push_back("--no-fsk");
    if (client || server) {
        for (const auto& token : extra) {
            const auto name = token.substr(0, token.find('='));
            if (name == "--replay" || name == "--diversity-config" || name == "--rf-serve")
                value_error("RF接続のCバックエンドでは未対応の追加引数です: " + name);
            if (name.compare(0, 5, "--rf-") == 0 || name == "--status-socket" || name == "--control-socket")
                value_error("RF接続の接続先・配信設定は設定画面で指定してください: " + name);
            if (server && name.compare(0, 7, "--dqpsk") == 0) value_error("RFサーバーの追加引数にはDQPSK設定を指定できません。");
            if (relay && name.compare(0, 7, "--dqpsk") == 0) value_error("復調済みフレーム配信にはDQPSK用IQがありません。DQPSK追加引数を外すかIQ配信を使用してください。");
        }
        const std::string host = strip(text_of(pref(in, server ? "rf_listen_host" : "rf_client_host", server ? "0.0.0.0" : "127.0.0.1")));
        if (host.empty() || host.find_first_of(" \t\r\n") != std::string::npos) value_error("Invalid RF host");
        const auto port = pref(in, "rf_port", 9850);
        if (!port.is_number_integer() || port.get<double>() < 1 || port.get<double>() > 65535) value_error("Invalid RF port");
        args.insert(args.end(), {server ? "--rf-listen" : "--rf-remote", host, "--rf-port", port.dump()});
        if (server) {
            const auto maximum = pref(in, "rf_max_clients", 4);
            if (!maximum.is_number_integer() || maximum.get<double>() < 1 || maximum.get<double>() > 16) value_error("Invalid RF maximum clients");
            args.insert(args.end(), {"--rf-max-clients", maximum.dump(), "--rf-iq-format", format});
        }
    }
    args.insert(args.end(), extra.begin(), extra.end());
    return args;
}

}  // namespace t98
