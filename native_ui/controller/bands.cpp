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
#include "bands.hpp"
#include "u8fs.hpp"
#include "reception_plan.hpp"

#include <cmath>
#include <cstdlib>
#include <algorithm>
#include <cctype>
#include <fstream>
#include <iterator>
#include <set>
#include <stdexcept>
#include <tuple>

namespace t98 {
using nlohmann::json;

namespace {

const unsigned char kBandTable[] = {
#include "band_table.inc"
};

std::int64_t json_int(const json& v) {   // Python int(x) for the values a user band file may hold
    if (v.is_number_integer()) return v.get<std::int64_t>();
    if (v.is_number_float()) return static_cast<std::int64_t>(v.get<double>());
    if (v.is_string()) {
        const std::string s = v.get<std::string>();
        std::size_t used = 0;
        const long long n = std::stoll(s, &used, 10);
        while (used < s.size() && std::isspace(static_cast<unsigned char>(s[used]))) ++used;
        if (used != s.size()) throw std::invalid_argument("int");
        return n;
    }
    throw std::invalid_argument("int");
}

std::string json_str(const json& v) { return v.is_string() ? v.get<std::string>() : v.dump(); }

std::string strip(const std::string& s) {
    const char* ws = " \t\n\r\f\v";
    const auto a = s.find_first_not_of(ws);
    if (a == std::string::npos) return "";
    return s.substr(a, s.find_last_not_of(ws) - a + 1);
}

std::size_t code_points(const std::string& s) {
    std::size_t n = 0;
    for (unsigned char c : s) if ((c & 0xC0) != 0x80) ++n;
    return n;
}

std::vector<ChannelInfo> uniform_channels(const std::string& group, std::int64_t first_hz, int count, const std::string& usage, int first_number) {
    std::vector<ChannelInfo> out;
    for (int i = 0; i < count; ++i) out.push_back({i + 1, group, first_number + i, first_hz + static_cast<std::int64_t>(i) * kSpacingHz, "", usage, ""});
    return out;
}

const std::vector<Band>& builtin_bands() {
    static const std::vector<Band> bands = [] {
        const json table = json::parse(kBandTable, kBandTable + sizeof(kBandTable));
        std::vector<Band> out;
        for (const auto& b : table["bands"]) {
            Band band{b["key"], b["name"], b["modulation"], b["voice_codec"], {}};
            for (const auto& c : b["channels"])
                band.channels.push_back({c[0].get<int>(), c[1], c[2].get<int>(), c[3].get<std::int64_t>(), c[4], c[5], c[6]});
            out.push_back(std::move(band));
        }
        return out;
    }();
    return bands;
}

}  // namespace

// load_custom_specs: the valid user bands of the file (key, name, first_hz, count, group, first_number, memo), in file order
std::vector<json> load_custom_specs(const std::string& path) {
    std::vector<json> specs;
    if (path.empty()) return specs;
    json data;
    try {
        std::ifstream in(P(path), std::ios::binary);
        if (!in) return specs;
        const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        data = json::parse(text);
    } catch (...) {
        return specs;
    }
    if (!data.is_object() || !data.contains("bands") || !data["bands"].is_array()) return specs;
    std::set<std::string> seen;
    for (const auto& b : builtin_bands()) seen.insert(b.key);
    for (const auto& item : data["bands"]) {
        try {
            if (!item.is_object()) continue;
            const std::string key = json_str(item.at("key")), name = json_str(item.at("name"));
            const std::int64_t first_hz = json_int(item.at("first_hz")), count = json_int(item.at("count"));
            const std::string group = item.contains("group") ? json_str(item["group"]) : "";
            const std::int64_t first_number = item.contains("first_number") ? json_int(item["first_number"]) : 1;
            const std::string memo = item.contains("memo") ? json_str(item["memo"]) : "";
            // CustomBandSpec.validate
            if (strip(name).empty()) continue;
            if (key.compare(0, 1, "u") != 0) continue;
            if (count < 1 || count > kFullChannelCount) continue;
            if (first_hz < 24000000 || first_hz > 1766000000) continue;
            if (code_points(group) > 12) continue;
            if (first_number < 0 || first_number > 9999) continue;
            if (!seen.insert(key).second) continue;
            specs.push_back({{"key", key}, {"name", name}, {"first_hz", first_hz}, {"count", count}, {"group", group}, {"first_number", first_number}, {"memo", memo}});
        } catch (...) {
            continue;
        }
    }
    return specs;
}

std::vector<Band> load_bands(const std::string& path) {
    std::vector<Band> bands = builtin_bands();
    for (const auto& spec : load_custom_specs(path)) {
        const std::string group = spec["group"];
        bands.push_back(Band{spec["key"], spec["name"], "4fsk", "auto", uniform_channels(group.empty() ? "CH" : group, spec["first_hz"].get<std::int64_t>(), spec["count"].get<int>(), "ユーザー定義", spec["first_number"].get<int>())});
    }
    return bands;
}

const Band* find_band(const std::vector<Band>& bands, const std::string& key) {
    for (const auto& b : bands) if (b.key == key) return &b;
    return nullptr;
}

const Band* band_for_raster(const std::vector<Band>& bands, double center_freq, int spacing, int num_channels) {
    if (spacing != kSpacingHz) return nullptr;
    for (const auto& b : bands)
        if (b.count() == num_channels && std::fabs(center_freq - static_cast<double>(b.center_hz())) < 1) return &b;
    return nullptr;
}

json default_config() {
    return json{
        {"sdr", {{"driver", "rtlsdr"}, {"device_args", ""}, {"sample_rate", 1200000.0}, {"center_freq", 351293750.0}, {"freq_offset", 0.0},
                 {"freq_err_offset", nullptr}, {"freq_correction", 0.0}, {"freq_auto", false}, {"tuner_gain", 30.0}, {"agc", true},
                 {"auto_gain", nullptr}, {"auto_gain_max", nullptr}, {"auto_gain_call_hold", false}, {"auto_gain_call_freqs", json::array()},
                 {"auto_gain_call_only", false}, {"lna_gain", nullptr}, {"vga_gain", nullptr}, {"amp", nullptr}, {"bias_tee", false},
                 {"gain_element", "TUNER"}, {"stream_args", nullptr}, {"antenna", nullptr}, {"bandwidth", nullptr}, {"lo_offset", nullptr}}},
        {"channelizer", {{"channel_spacing", 6250}, {"num_channels", 30}, {"pfb_num_channels", 48}, {"resamp2_interp", 10}}},
        {"demod", {{"squelch_threshold", -25.0}, {"squelch_alpha", 1.0}}},
    };
}

namespace {

double number(const json& v) {
    if (v.is_boolean()) return v.get<bool>() ? 1.0 : 0.0;
    if (v.is_number()) return v.get<double>();
    throw std::runtime_error("not a number");
}

// parse_call_frequencies: a sorted tuple of positive rounded Hz, from a list or a comma-separated string
json parse_call_frequencies(const json& value) {
    std::vector<json> items;
    if (value.is_string()) {
        const std::string s = value.get<std::string>();
        std::size_t start = 0;
        while (start <= s.size()) {
            const auto comma = s.find(',', start);
            const std::string item = s.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
            if (!strip(item).empty()) items.push_back(item);
            if (comma == std::string::npos) break;
            start = comma + 1;
        }
    } else if (value.is_array()) {
        for (const auto& v : value) items.push_back(v);
    } else if (!value.is_null()) {
        throw std::runtime_error("not iterable");
    }
    std::set<std::int64_t> out;
    for (const auto& item : items) {
        double d;
        if (item.is_string()) {
            const std::string t = strip(item.get<std::string>());
            char* end = nullptr;
            d = std::strtod(t.c_str(), &end);
            if (t.empty() || *end) throw std::runtime_error("bad frequency");
        } else {
            d = number(item);
        }
        if (!std::isfinite(d)) throw std::runtime_error("bad frequency");
        const std::int64_t f = static_cast<std::int64_t>(std::nearbyint(d));
        if (f <= 0) throw std::runtime_error("Invalid channel frequency");
        out.insert(f);
    }
    return json(std::vector<std::int64_t>(out.begin(), out.end()));
}

// HackRFGains.from_total
json hackrf_from_total_plain(double total, bool amp) {
    if (!std::isfinite(total)) throw std::runtime_error("HackRF gain must be finite");
    const double clipped = std::max(0.0, std::min(102.0, total - (amp ? 11 : 0)));
    const int analog = static_cast<int>(std::floor(clipped / 2.0)) * 2;
    int best_lna = -1, best_vga = 0;
    for (int lna = 0; lna <= 40; lna += 8) {
        const int vga = analog - lna;
        if (vga < 0 || vga > 62) continue;
        // min by (abs(lna - vga), -lna): the first of equal keys wins, as for min(); lna rises so a tie keeps the earlier (lower lna)
        if (best_lna < 0 || std::abs(lna - vga) < std::abs(best_lna - best_vga) ||
            (std::abs(lna - vga) == std::abs(best_lna - best_vga) && -lna < -best_lna)) { best_lna = lna; best_vga = vga; }
    }
    if (best_lna < 0) throw std::runtime_error("no gain split");
    return json{{"lna", best_lna}, {"vga", best_vga}, {"amp", amp}};
}

void check_hackrf(const json& gains) {   // HackRFGains.__post_init__
    for (const auto& [name, maximum, step] : {std::tuple<const char*, double, double>{"lna", 40, 8}, {"vga", 62, 2}}) {
        const json& v = gains[name];
        if (v.is_boolean() || !v.is_number()) throw std::runtime_error("HackRF gain must be a finite gain in dB");
        const double d = v.get<double>();
        if (!std::isfinite(d) || d < 0 || d > maximum || std::fmod(d, step) != 0) throw std::runtime_error("HackRF gain step");
    }
    if (!gains["amp"].is_boolean()) throw std::runtime_error("HackRF AMP must be true or false");
}

}  // namespace

json hackrf_from_total(double total, bool amp) {
    json out = hackrf_from_total_plain(total, amp);
    out["total"] = static_cast<double>(out["lna"].get<double>() + out["vga"].get<double>() + (amp ? 11 : 0));
    return out;
}

json resolved_hackrf_gains(const json& sdr) {
    double legacy = number(sdr.at("tuner_gain"));
    if (legacy == 30) legacy = 80.0;
    const json defaults = hackrf_from_total_plain(legacy, false);
    json out = {{"lna", sdr["lna_gain"].is_null() ? defaults["lna"] : sdr["lna_gain"]},
                {"vga", sdr["vga_gain"].is_null() ? defaults["vga"] : sdr["vga_gain"]},
                {"amp", sdr["amp"].is_null() ? defaults["amp"] : sdr["amp"]}};
    check_hackrf(out);
    out["total"] = static_cast<double>(number(out["lna"]) + number(out["vga"]) + (out["amp"].get<bool>() ? 11 : 0));
    return out;
}

double resolved_freq_err_offset(const json& sdr) {
    if (!sdr["freq_err_offset"].is_null()) return number(sdr["freq_err_offset"]);
    return sdr["driver"] == "rtlsdr" ? -340.0 : 0.0;
}

namespace {

void post_init(json& sdr) {   // SdrConfig.__post_init__
    sdr["auto_gain_call_freqs"] = parse_call_frequencies(sdr["auto_gain_call_freqs"]);
    if (sdr["driver"] == "hackrf") resolved_hackrf_gains(sdr);
}

void merge_section(json& target, const json& values, const char* name) {
    if (!values.is_object()) throw std::runtime_error(std::string("section is not a table: ") + name);
    for (const auto& [key, v] : values.items())
        if (!target.contains(key)) throw std::runtime_error(std::string("Unknown ") + name + " keys in config: " + key);
    for (const auto& [key, v] : values.items()) target[key] = v;
}

}  // namespace

json config_from_toml(const json& document) {
    for (const auto& [name, v] : document.items())
        if (name != "sdr" && name != "channelizer" && name != "demod" && name != "reception")
            throw std::runtime_error("Unknown config sections: " + name);
    if (document.contains("reception")) parse_reception(document["reception"]);   // a typo surfaces at start, like the other sections
    json config = default_config();
    if (document.contains("sdr")) merge_section(config["sdr"], document["sdr"], "SdrConfig");
    if (document.contains("channelizer")) merge_section(config["channelizer"], document["channelizer"], "ChannelizerConfig");
    if (document.contains("demod")) merge_section(config["demod"], document["demod"], "DemodConfig");
    post_init(config["sdr"]);
    return config;
}

json apply_band(const json& config, const Band& band) {
    json out = config;
    json& sdr = out["sdr"];
    const double reference = number(sdr["center_freq"]) + number(sdr["freq_offset"]);
    const double scale = reference <= 0 ? 1.0 : (static_cast<double>(band.center_hz()) + number(sdr["freq_offset"])) / reference;
    const double offset = resolved_freq_err_offset(sdr) * scale;
    sdr["center_freq"] = static_cast<double>(band.center_hz());
    sdr["freq_err_offset"] = offset;
    if (band.key == "t99") {
        if (sdr["driver"] == "rtlsdr")
            throw std::runtime_error("RTL-SDRではコミュニティ無線18chを同時受信できません。8 MS/s以上の広帯域受信機（HackRF等）を選んでください。");
        sdr["sample_rate"] = std::max(number(sdr["sample_rate"]), 8000000.0);
        sdr["bandwidth"] = std::max(sdr["bandwidth"].is_number() ? number(sdr["bandwidth"]) : 0.0, 6400000.0);
        sdr["lo_offset"] = 0.0;
        out["channelizer"]["pfb_num_channels"] = std::max(number(out["channelizer"]["pfb_num_channels"]), 1024.0);
    }
    post_init(sdr);
    json& channelizer = out["channelizer"];
    if (!channelizer["pfb_num_channels"].is_number() || channelizer["pfb_num_channels"].get<double>() < band.count()) {
        int pfb = kFullPfbChannels;
        while (pfb < band.count()) pfb *= 2;
        channelizer["pfb_num_channels"] = pfb;
    }
    if (band.count() > 126) {
        const double span = number(channelizer["pfb_num_channels"]) * kSpacingHz;
        const double rate = sdr["driver"] == "hackrf" ? std::max(2000000.0, std::ceil(span / 2000000.0) * 2000000.0) : span;
        sdr["sample_rate"] = std::max(number(sdr["sample_rate"]), rate);
        sdr["bandwidth"] = std::max(sdr["bandwidth"].is_number() ? number(sdr["bandwidth"]) : 0.0, span);
    }
    channelizer["channel_spacing"] = kSpacingHz;
    channelizer["num_channels"] = band.count();
    return out;
}

}  // namespace t98
