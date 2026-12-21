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
#include "status_core.hpp"

#include "device_calibration.hpp"

#include <algorithm>
#include <cstring>
#include <map>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "reception_plan.hpp"
#include "start_args.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace fs = std::filesystem;
using nlohmann::json;
using nlohmann::ordered_json;

namespace {

const unsigned char kStatic[] = {
#include "status_static.inc"
};

const ordered_json& static_tables() {
    static const ordered_json tables = ordered_json::parse(kStatic, kStatic + sizeof(kStatic));
    return tables;
}

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}

double as_double(const json& v) { return v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : v.get<double>(); }

std::string text_of(const json& v) {
    if (v.is_string()) return v.get<std::string>();
    if (v.is_boolean()) return v.get<bool>() ? "True" : "False";
    if (v.is_number_integer()) return std::to_string(v.get<std::int64_t>());
    if (v.is_number_float()) return python_float_repr(v.get<double>());
    return v.dump();
}

}  // namespace

const json& static_python_actions() {
    static const json names = json::parse(static_tables()["python_actions"].dump());
    return names;
}

ConfiguredState configure_state(const std::string& profile_in, const std::string& band_in, const std::string& custom_bands, const std::string& calibration_path) {
    ConfiguredState out;
    out.profile = profile_in;
    if (!out.profile.empty() && !fs::is_regular_file(P(out.profile))) { out.profile_error = "保存されたプロファイルが見つかりません。"; out.profile.clear(); }
    const auto bands = load_bands(custom_bands);
    json config = default_config();
    if (!out.profile.empty()) {
        std::ifstream in(P(out.profile), std::ios::binary);
        if (!in) throw std::runtime_error("cannot open the profile");
        json document;
        std::string error;
        if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error)) throw std::runtime_error(error);
        config = config_from_toml(document);
        calibration::apply_saved_offset(config["sdr"], calibration_path);   // the unit's own calibration wins
        out.profile_config = config;
        out.sdr_settings = document.contains("sdr") && document["sdr"].is_object() ? document["sdr"] : json::object();
    }
    out.band = band_in;
    if (!out.band.empty()) {
        if (const Band* b = find_band(bands, out.band)) config = apply_band(config, *b);
        else out.band.clear();
    }
    const json& sdr = config["sdr"];
    const json& ch = config["channelizer"];
    const Band* plan = !out.band.empty() ? find_band(bands, out.band) : nullptr;
    if (!plan) plan = band_for_raster(bands, as_double(sdr["center_freq"]), ch["channel_spacing"].get<int>(), ch["num_channels"].get<int>());
    if (plan) {
        out.channels = plan->channels;
        out.plan = plan->key;
    } else {
        const int count = ch["num_channels"].get<int>();
        for (int i = 0; i < count; ++i) {
            const double f = as_double(sdr["center_freq"]) + (i - count / 2) * static_cast<double>(ch["channel_spacing"].get<int>());
            out.channels.push_back({i + 1, "CH", i + 1, static_cast<std::int64_t>(f), "", "", ""});   // the frequency is a float in Python: only the integral raster occurs
        }
    }
    out.gain = as_double(sdr["tuner_gain"]);
    out.auto_gain = truthy(sdr["auto_gain"].is_null() ? sdr["agc"] : sdr["auto_gain"]);
    out.hardware_agc = truthy(sdr["agc"]);
    out.squelch = as_double(config["demod"]["squelch_threshold"]);
    if (sdr["driver"] == "hackrf") {
        out.hackrf = resolved_hackrf_gains(sdr);
        out.gain = out.hackrf["total"].get<double>();
    }
    out.config = std::move(config);
    return out;
}

ordered_json process_chip(const ChipSource& v) {
    static const std::map<std::string, std::string> labels = {{"backend", "RF"}, {"protocol", "プロトコル"}, {"secret", "秘話解析"}, {"audio", "音声"}};
    static const std::map<std::string, std::string> texts = {{"starting", "起動中…"}, {"warn", "要確認"}, {"stalled", "応答なし"}, {"exited", "停止"}};
    std::string tone;
    if (v.state == "EXITED") tone = "exited";
    else if (v.state == "STALLED") tone = "stalled";
    else if (v.state != "RUNNING") tone = "starting";
    else {
        std::string detail = v.detail;
        const char* ws = " \t\n\r\f\v";
        const auto a = detail.find_first_not_of(ws);
        detail = a == std::string::npos ? "" : detail.substr(a, detail.find_last_not_of(ws) - a + 1);
        tone = "running";
        if (!detail.empty() && detail != "OK") {
            std::size_t pos = 0;
            while (pos < detail.size()) {
                while (pos < detail.size() && std::strchr(ws, detail[pos])) ++pos;
                const auto end = detail.find_first_of(ws, pos);
                const std::string token = detail.substr(pos, end == std::string::npos ? std::string::npos : end - pos);
                if (!token.empty() && token.find('=') == std::string::npos) { tone = "warn"; break; }
                if (end == std::string::npos) break;
                pos = end;
            }
        }
    }
    std::string detail = v.detail;
    if (tone == "starting" && detail.empty()) detail = "最初の報告待ち（SDRを開いている途中など）";
    const auto label = labels.find(v.name);
    const auto text = texts.find(tone);
    return ordered_json{{"name", v.name}, {"label", label == labels.end() ? v.name : label->second}, {"state", v.state}, {"tone", tone},
                        {"text", text == texts.end() ? "" : text->second}, {"detail", detail}, {"pid", v.pid ? json(*v.pid) : json(nullptr)}, {"script", v.script_name}, {"silent", v.silent_seconds}};
}

std::vector<std::pair<int, std::int64_t>> raster_frequencies(const json& config) {
    std::vector<std::pair<int, std::int64_t>> out;
    const int n = config["channelizer"]["num_channels"].get<int>();
    const double centre = as_double(config["sdr"]["center_freq"]) + as_double(config["sdr"]["freq_offset"]);
    const double spacing = as_double(config["channelizer"]["channel_spacing"]);
    const auto bands = load_bands("");
    const Band* band = band_for_raster(bands, as_double(config["sdr"]["center_freq"]), static_cast<int>(spacing), n);
    for (int i = 0; i < n; ++i) {
        const double offset = band ? band->channels[i].frequency_hz - as_double(config["sdr"]["center_freq"]) : (i - n / 2) * spacing;
        out.push_back({i + 1, static_cast<std::int64_t>(std::nearbyint(centre + offset))});
    }
    return out;
}

std::vector<ProfileEntry> list_profiles(const std::string& directory, const std::string& current) {
    std::vector<ProfileEntry> out;
    std::error_code error;
    if (!directory.empty() && fs::is_directory(P(directory), error)) {
        for (const auto& entry : fs::directory_iterator(P(directory), error)) {
            fs::path p = entry.path();
            if (lower(U(p.extension())) == ".toml" && entry.is_regular_file(error)) out.push_back({U(p.stem()), U(p.make_preferred())});
        }
        std::sort(out.begin(), out.end(), [](const ProfileEntry& a, const ProfileEntry& b) { return lower(a.path) < lower(b.path); });
    }
    if (!current.empty() && fs::is_regular_file(P(current), error) &&
        std::none_of(out.begin(), out.end(), [&](const ProfileEntry& e) { return e.path == current; }))
        out.push_back({U(P(current).stem()), current});
    return out;
}

ordered_json view_preferences(const json& prefs) {
    ordered_json out = ordered_json::object();
    auto get = [&](const char* name, const json& fallback) { return prefs.contains(name) ? prefs[name] : fallback; };
    {   // detail_cards_open: bool
        const std::string t = lower(text_of(get("detail_cards_open", false)));
        out["detail_cards_open"] = (t == "true" || t == "1");
    }
    {   // cards_view: 'list' | 'tiles'
        const json v = get("cards_view", "list");
        out["cards_view"] = (v.is_string() && (v == "list" || v == "tiles")) ? v.get<std::string>() : "list";
    }
    {   // card_zoom: float in 0.1..1.2
        double zoom = 1.0;
        const std::string t = text_of(get("card_zoom", 1.0));
        char* end = nullptr;
        const double d = std::strtod(t.c_str(), &end);
        bool ok = !t.empty() && !*end && t.find_first_of("xX") == std::string::npos;
        zoom = (ok && d >= 0.1 && d <= 1.2) ? d : 1.0;
        out["card_zoom"] = zoom;
    }
    return out;
}

ordered_json build_core_status(const StatusInputs& in) {
    ordered_json value = ordered_json::object();
    value["state"] = in.state;
    value["error"] = in.error;
    value["mock"] = in.mock;
    value["profile"] = in.profile;
    value["band"] = in.band;
    value["power"] = ordered_json{{"prevent_sleep", in.prevent_sleep}, {"active", in.power_active}, {"error", in.power_error}};
    ordered_json profiles = ordered_json::array();
    for (const auto& p : in.profiles) profiles.push_back(ordered_json{{"name", p.name}, {"path", p.path}});
    value["profiles"] = profiles;
    ordered_json bands = ordered_json::array();
    for (const auto& b : load_bands(in.custom_bands)) bands.push_back(ordered_json{{"key", b.key}, {"name", b.name}});
    value["bands"] = bands;
    value["gain"] = in.configured.gain;
    value["auto_gain"] = in.configured.auto_gain;
    value["hardware_agc"] = in.configured.hardware_agc;
    value["squelch"] = in.configured.squelch;
    value["driver"] = in.configured.config["sdr"]["driver"];
    value["channels"] = static_cast<int>(in.configured.channels.size());
    value["has_data"] = in.has_data;
    value["volume"] = in.volume;
    value["voice_output"] = in.voice_output;
    ordered_json processes = ordered_json::array();
    for (const auto& p : in.processes) processes.push_back(process_chip(p));
    value["processes"] = processes;
    value["message"] = in.message;
    ordered_json roles = ordered_json::object();
    static const char* names[] = {"exclude", "mute", "solo", "priority", "notify"};
    for (int i = 0; i < 5; ++i) {
        ordered_json slots = ordered_json::array();
        for (const auto& [slot, frequency] : in.slot_frequency) if (in.roles[i].count(frequency)) slots.push_back(slot);
        roles[names[i]] = slots;
    }
    value["roles"] = roles;
    value["role_menu"] = static_tables()["role_menu"];
    value["view"] = view_preferences(in.view_preferences);
    value["audio_schema"] = static_tables()["audio_schema"];
    value["spectrum_note"] = in.spectrum_note;
    value["playing_levels"] = in.state == "running" ? in.playing_levels : ordered_json::array();
    for (const auto& [key, v] : in.extra.items()) value[key] = v;
    return value;
}

}  // namespace t98
