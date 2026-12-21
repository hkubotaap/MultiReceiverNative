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
#include "config_preview.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

#include <filesystem>

#include "reception_plan.hpp"
#include "status_core.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace preview {
using nlohmann::json;

namespace {

double num(const json& v) { return v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : v.get<double>(); }
long long round_even(double x) { return static_cast<long long>(std::nearbyint(x)); }
std::string fmt(const char* format, double value) { char b[96]; std::snprintf(b, sizeof b, format, value); return b; }

// format(value, ',.0f') and (with a sign) '+,.0f'
std::string grouped(double value, bool sign) {
    std::string text = fmt("%.0f", std::fabs(value));
    std::string out;
    for (std::size_t i = 0; i < text.size(); ++i) { if (i && (text.size() - i) % 3 == 0) out += ','; out += text[i]; }
    const bool negative = std::signbit(value) && value != 0;
    return (negative ? "-" : sign ? "+" : "") + out;
}

long long gcd(long long a, long long b) { while (b) { const long long t = a % b; a = b; b = t; } return a < 0 ? -a : a; }

// Fraction(n, d).limit_denominator(max_denominator) as (numerator, denominator)
std::pair<long long, long long> limit_denominator(long long n, long long d, long long max_denominator) {
    const long long g = gcd(n, d);
    n /= g; d /= g;
    if (d <= max_denominator) return {n, d};
    long long p0 = 0, q0 = 1, p1 = 1, q1 = 0, a_n = n, a_d = d;
    while (true) {
        const long long a = a_n / a_d;
        const long long q2 = q0 + a * q1;
        if (q2 > max_denominator) break;
        const long long np = p0 + a * p1;
        p0 = p1; q0 = q1; p1 = np; q1 = q2;
        const long long rest = a_n - a * a_d;
        a_n = a_d; a_d = rest;
    }
    const long long k = (max_denominator - q0) / q1;
    const long long bp = p0 + k * p1, bq = q0 + k * q1;   // bound1
    // |p1/q1 - n/d| <= |bp/bq - n/d|
    const long long left = std::llabs(p1 * d - n * q1) * bq, right = std::llabs(bp * d - n * bq) * q1;
    return left <= right ? std::make_pair(p1, q1) : std::make_pair(bp, bq);
}

const Band* raster_band(const std::vector<Band>& bands, const json& config) {
    return band_for_raster(bands, num(config["sdr"]["center_freq"]), config["channelizer"]["channel_spacing"].get<int>(), config["channelizer"]["num_channels"].get<int>());
}

double auto_lo_offset(const json& config, const std::vector<Band>& bands) {
    const Band* band = raster_band(bands, config);
    if (band && band->key == "t99") return 0.0;
    const auto& ch = config["channelizer"];
    const double spacing = static_cast<double>(ch["channel_spacing"].get<int>());
    const int count = ch["num_channels"].get<int>();
    const double top_edge = count - 1 - count / 2 + 0.5;
    const double span = num(ch["pfb_num_channels"]) / 2;
    const double bins = static_cast<double>(round_even((top_edge + span) / 2));
    if (bins - top_edge < 4) return 0.0;
    if ((bins + span) * spacing > num(config["sdr"]["sample_rate"]) / 2 * 0.9) return 0.0;
    return bins * spacing;
}

std::string g(double v) { return fmt("%g", v); }

const char* const kCodecs[][2] = {{"auto", "自動（帯域の既定）"}, {"ambe2", "AMBE+2"}, {"ralcwi", "RALCWI"}, {"tokuder", "TOKUDER（STD-T99）"}};
const char* const kModulations[][2] = {{"auto", "自動（帯域の既定）"}, {"4fsk", "4値FSK"}, {"pi4qpsk", "π/4シフトQPSK"}};
const char* const kSwitches[] = {"fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger"};
}  // namespace

Rates derive_rates(const json& config, const std::vector<Band>& bands) {
    const auto& sdr = config["sdr"];
    const auto& ch = config["channelizer"];
    const double pfb = num(ch["pfb_num_channels"]), channels = num(ch["num_channels"]), sample_rate = num(sdr["sample_rate"]), spacing = num(ch["channel_spacing"]);
    auto text = [](double v) { return fmt("%g", v); };
    if (pfb < channels) throw std::runtime_error("pfb_num_channels (" + text(pfb) + ") must be >= num_channels (" + text(channels) + ")");
    if (sample_rate <= 0) throw std::runtime_error("sample_rate must be positive, got " + text(sample_rate));
    Rates r;
    r.post_resamp1 = pfb * spacing;
    const auto [n, d] = limit_denominator(round_even(r.post_resamp1), round_even(sample_rate), 10000);
    r.interp = n;
    r.decim = d;
    r.post_pfb = r.post_resamp1 / pfb;
    r.demod_rate = r.post_pfb * num(ch["resamp2_interp"]);
    const double achieved_post = sample_rate * static_cast<double>(r.interp) / static_cast<double>(r.decim);
    r.bin_width_error = achieved_post / pfb - spacing;
    const Band* band = raster_band(bands, config);
    if (band && band->key == "t99" && (pfb < 1024 || sample_rate < 8000000)) throw std::runtime_error("コミュニティ無線18chの同時受信には8 MS/s以上・1024分割の帯域設定が必要です。");
    return r;
}

double resolve_lo_offset(const json& config, const std::vector<Band>& bands) {
    const auto& sdr = config["sdr"];
    if (!sdr["lo_offset"].is_null()) return num(sdr["lo_offset"]);
    if (sdr["driver"] == "hackrf") return auto_lo_offset(config, bands);
    return 0.0;
}

Preview summarize(const json& config, bool saved_calibration, const std::vector<Band>& bands) {
    const auto& sdr = config["sdr"];
    Rates rates;
    try {
        rates = derive_rates(config, bands);
    } catch (const std::exception& e) {
        return {false, "", std::string("Invalid channelizer / rate settings: ") + e.what()};
    }
    const std::string driver = sdr["driver"].get<std::string>();
    auto text_of = [](const json& v) { return v.is_string() ? v.get<std::string>() : std::string(); };
    // bandwidth: an explicit value (0 = leave alone), else the driver's automatic one (rtlsdr) or the sample rate
    double bandwidth = 0;
    bool has_bandwidth = false;
    if (!sdr["bandwidth"].is_null()) { bandwidth = num(sdr["bandwidth"]); has_bandwidth = bandwidth != 0; }
    else if (driver != "rtlsdr") { bandwidth = num(sdr["sample_rate"]); has_bandwidth = bandwidth != 0; }
    std::string stream_args = sdr["stream_args"].is_null() ? (driver == "rtlsdr" ? "bufflen=16384" : "") : text_of(sdr["stream_args"]);
    const bool auto_gain = sdr["auto_gain"].is_null() ? driver == "hackrf" : sdr["auto_gain"].get<bool>();
    std::string gain_desc;
    if (driver == "hackrf") {
        const json gains = resolved_hackrf_gains(sdr);
        gain_desc = std::string(auto_gain ? "Auto (start " : "Manual (") + "LNA " + g(num(gains["lna"])) + " dB, VGA " + g(num(gains["vga"])) + " dB, AMP " + (gains["amp"].get<bool>() ? "ON" : "OFF") + ")";
    } else if (auto_gain) {
        gain_desc = "Auto (start " + g(num(sdr["tuner_gain"])) + " dB)";
    } else if (sdr["agc"].get<bool>()) {
        gain_desc = "AGC";
    } else {
        const std::string element = text_of(sdr["gain_element"]);
        gain_desc = g(num(sdr["tuner_gain"])) + " dB (" + (element.empty() ? "overall" : element) + ")";
    }
    const std::string err_note = saved_calibration ? " · saved calibration" : "";
    const double lo = resolve_lo_offset(config, bands);
    const std::string lo_desc = lo != 0 ? grouped(lo, true) + " Hz (LO in the guard bins" + (sdr["lo_offset"].is_null() ? ", automatic" : "") + ")" : "0 (LO at the band centre)";
    const double err = resolved_freq_err_offset(sdr);
    const double tuned = num(sdr["center_freq"]) + num(sdr["freq_offset"]) + err;
    const std::string device_args = text_of(sdr["device_args"]);
    const std::string antenna = text_of(sdr["antenna"]);
    std::vector<std::string> lines = {
        "Device      : driver=" + driver + (device_args.empty() ? "" : "," + device_args),
        "Sample rate : " + grouped(num(sdr["sample_rate"]), false) + " Hz",
        "Tuned freq  : " + grouped(tuned, false) + " Hz  (err " + fmt("%+g", err) + " Hz" + err_note + ")",
        "LO offset   : " + lo_desc,
        "Antenna     : " + (antenna.empty() ? std::string("(driver default)") : antenna),
        std::string("Bias tee    : ") + (sdr["bias_tee"].get<bool>() ? "on" : "off"),
        "Bandwidth   : " + (has_bandwidth ? grouped(bandwidth, false) + " Hz" : std::string("(device default)")),
        "Stream args : " + (stream_args.empty() ? std::string("(none)") : stream_args),
        "Gain        : " + gain_desc,
        "Squelch     : " + g(num(config["demod"]["squelch_threshold"])) + " dB",
        "Channels    : " + std::to_string(config["channelizer"]["num_channels"].get<long long>()) + "  (bin width err " + fmt("%+.3f", rates.bin_width_error) + " Hz)"};
    std::string summary;
    for (std::size_t i = 0; i < lines.size(); ++i) summary += (i ? "\n" : "") + lines[i];
    return {true, summary, ""};
}

Preview preview_config(const std::string& profile, const std::optional<double>& override_hz, const std::string& band_key, const std::string& custom_bands, const std::string& calibration_path) {
    const auto bands = load_bands(custom_bands);
    auto with_band = [&](json config) -> Preview {
        if (!band_key.empty()) {
            const Band* band = find_band(bands, band_key);
            if (!band) return {false, "", "'" + band_key + "'"};
            try { config = apply_band(config, *band); } catch (const std::exception& e) { return {false, "", e.what()}; }
        }
        return summarize(config, override_hz.has_value(), bands);
    };
    const bool no_profile = profile.find_first_not_of(" \t\r\n") == std::string::npos;
    if (!band_key.empty() && no_profile) {
        json config = default_config();
        if (override_hz) config["sdr"]["freq_err_offset"] = *override_hz;
        return with_band(config);
    }
    if (no_profile) {
        std::string summary = "No config file — built-in defaults (rtlsdr / 1.2 MHz).";
        if (override_hz) summary += "\nFreq err offset : " + fmt("%+g", *override_hz) + " Hz (saved calibration)";
        return {true, summary, ""};
    }
    std::error_code ec;
    if (!std::filesystem::exists(P(profile), ec)) return {false, "", "Config file not found: " + profile};
    json config;
    try {
        config = configure_state(profile, "", custom_bands, calibration_path).profile_config;
    } catch (const std::exception& e) {
        return {false, "", std::string("Could not read config: ") + e.what()};
    }
    if (override_hz) config["sdr"]["freq_err_offset"] = *override_hz;
    return with_band(config);
}

nlohmann::ordered_json overview(const json& plan, const std::string& error, bool editable, const std::string& current_band, const std::vector<Band>& bands) {
    using OJ = nlohmann::ordered_json;
    const OJ empty = OJ::parse(parse_reception(nullptr)["default"].dump());
    auto as_ordered = [](const json& j) { return OJ::parse(j.dump()); };
    auto codec_label = [](const std::string& key) { for (auto& c : kCodecs) if (key == c[0]) return std::string(c[1]); return key; };
    OJ rows = OJ::array();
    for (const auto& band : bands) {
        const Resolved r = resolve_reception(plan, &band, band.channels.empty() ? std::nullopt : std::optional<double>(static_cast<double>(band.channels[0].frequency_hz)), bands);
        const json& own = plan["bands"].contains(band.key) ? plan["bands"][band.key] : json::parse(empty.dump());
        OJ row = {{"key", band.key}, {"name", band.name}, {"current", band.key == current_band}, {"own", as_ordered(own)}, {"band_codec", band.voice_codec}, {"band_modulation", band.modulation},
                  {"codec", r.codec}, {"codec_label", r.codec != "auto" ? codec_label(r.codec) : std::string("AMBE+2／RALCWI（極性で判別）")}, {"codec_source", r.codec_source},
                  {"modulation", r.modulation}, {"modulation_label", r.modulation == "4fsk" ? "4値FSK" : r.modulation == "auto" ? "4値FSK／π/4シフトQPSK（混在）" : r.modulation == "pi4qpsk" ? "π/4シフトQPSK" : r.modulation},
                  {"modulation_source", r.modulation_source}, {"note", r.modulation == "pi4qpsk" ? "π/4シフトQPSKの音声復調は未実装です（4値FSKとして受信します）。" : ""},
                  {"fsk", r.fsk}, {"dqpsk", r.dqpsk}, {"iq_channel", r.iq_channel}, {"iq_manual", r.iq_manual}, {"iq_trigger", r.iq_trigger}};
        OJ switches = OJ::object();
        for (const char* name : kSwitches) switches[name] = as_ordered(own[name]);
        row["own_switches"] = switches;
        rows.push_back(row);
    }
    OJ codecs = OJ::array(), modulations = OJ::array();
    for (auto& c : kCodecs) codecs.push_back(OJ::array({c[0], c[1]}));
    for (auto& m : kModulations) modulations.push_back(OJ::array({m[0], m[1]}));
    return {{"editable", editable}, {"error", error.empty() ? OJ(nullptr) : OJ(error)}, {"default", as_ordered(plan["default"])}, {"codecs", codecs}, {"modulations", modulations}, {"bands", rows}};
}

}  // namespace preview
}  // namespace t98
