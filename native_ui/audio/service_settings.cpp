/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "service_settings.hpp"

#include <cmath>
#include <fstream>
#include <filesystem>
#include <iterator>

extern "C" {
#include "key_store.h"
}

#include "audio_options.hpp"
#include "audio_settings.hpp"   // the controller's (resolve_data_dir, restore_data_dir, excluded_frequencies)
#include "u8fs.hpp"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;
namespace ao = t98::audio_options;

namespace {
const unsigned char kEngineIds[] = {
#include "engine_ids.inc"
};

const json& engine_ids() {
    static const json ids = json::parse(std::string(reinterpret_cast<const char*>(kEngineIds), sizeof kEngineIds));
    return ids;
}

bool engine_known(const char* kind, const std::string& id) {
    for (const auto& e : engine_ids()[kind]) if (e == id) return true;
    return false;
}

const char* const kBooleans[] = {"speaker_agc", "noise_suppression", "crc_concealment", "fill_lost_frames", "voice_output", "recording", "record_frame_bits", "hq_resampler", "soft_voice_fec", "pitch_plc",
                                 "flywheel_recovery", "secret_live_buffer", "rich_undefined_as_voice", "ambe_high_band_shelf", "ai_denoise", "ralcwi_pitch_preview", "ralcwi_synth", "ralcwi_decode",
                                 "ralcwi_fec", "ralcwi_soft_fec", "ralcwi_short_conceal", "radio_input"};
const char* const kListen[] = {"agc_target_db", "agc_max_boost_db", "agc_floor_db", "listen_gain_db", "listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"};
const char* const kFrequencySets[] = {"excluded_frequencies", "solo_frequencies", "priority_frequencies", "mute_frequencies"};

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

bool is_int_not_bool(const json& v) { return v.is_number_integer(); }

json one(const char* name, const json& raw) { return json{{name, raw}}; }

json sorted_set(const json& value) {
    const auto list = excluded_frequencies(value);
    json out = json::array();
    for (auto f : list) out.push_back(f);
    return out;
}

// csv.reader over the whole text: rows of fields (quotes, doubled quotes, embedded line breaks)
std::vector<std::vector<std::string>> csv_rows(const std::string& text) {
    std::vector<std::vector<std::string>> rows;
    std::vector<std::string> row;
    std::string field;
    bool quoted = false, started = false;
    auto end_row = [&] { if (started || !row.empty()) { row.push_back(field); rows.push_back(row); } row.clear(); field.clear(); started = false; };
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char c = text[i];
        if (quoted) {
            if (c == '"') { if (i + 1 < text.size() && text[i + 1] == '"') { field.push_back('"'); ++i; } else quoted = false; }
            else field.push_back(c);
        } else if (c == '"' && field.empty()) { quoted = true; started = true; }
        else if (c == ',') { row.push_back(field); field.clear(); started = true; }
        else if (c == '\r' || c == '\n') { if (c == '\r' && i + 1 < text.size() && text[i + 1] == '\n') ++i; end_row(); }
        else { field.push_back(c); started = true; }
    }
    end_row();
    return rows;
}
}  // namespace

ManualKeys load_keys(const std::string& path) {
    ManualKeys keys;
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return keys;
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);
    for (const auto& row : csv_rows(text)) {
        if (row.size() < 3) continue;
        std::int32_t key = 0;
        if (t98_key_parse(row[2].data(), row[2].size(), 0, &key) != 0 || key <= 0) continue;
        const std::string csm = strip(row[0]), frequency = strip(row[1]), user = row.size() > 3 ? strip(row[3]) : std::string();
        if (!csm.empty()) keys.by_csm[csm] = key;
        else if (!user.empty()) keys.by_user[user] = key;
        else if (!frequency.empty()) keys.by_frequency[frequency] = key;
    }
    return keys;
}

ServiceSettings::ServiceSettings(const std::string& path, const std::string& record_dir, const std::string& repo_root) : path_(path), repo_root_(repo_root) {
    values_ = {{"speaker_agc", true}, {"noise_suppression", true}, {"crc_concealment", true}, {"fill_lost_frames", true}, {"crc_min_percent", 85}, {"playback_quality_min_percent", 85},
               {"hq_resampler", true}, {"ambe_high_band_shelf", true}, {"playback_engine", "auto"}, {"ralcwi_playback_engine", "auto"}, {"playback_mode", "simultaneous"},
               {"soft_voice_fec", true}, {"pitch_plc", true}, {"flywheel_recovery", true}, {"secret_live_buffer", false}, {"ai_denoise", false}, {"ralcwi_pitch_preview", false},
               {"ralcwi_synth", false}, {"ralcwi_decode", true}, {"ralcwi_fec", true}, {"ralcwi_soft_fec", false}, {"ralcwi_short_conceal", true}, {"ralcwi_model_path", ""},
               {"radio_input", false}, {"radio_input_device", "respeaker"}, {"radio_input_frequency", 0}, {"radio_input_channel", "raw"}, {"rich_undefined_as_voice", false},
               {"voice_output", true}, {"recording", true}, {"record_frame_bits", false}, {"min_recording_seconds", 1.0}, {"record_crc_min_percent", 50}, {"max_recordings", 4},
               {"excluded_frequencies", json::array()}, {"solo_frequencies", json::array()}, {"priority_frequencies", json::array()}, {"mute_frequencies", json::array()},
               {"priority_duck_percent", 25}, {"playback_buffer_frames", 4}, {"max_playback_channels", 2}, {"speaker_device", ""}, {"volume", 1.0},
               {"data_dir", resolve_data_dir(record_dir, repo_root)}};
}

const json& ServiceSettings::poll(double now) {
    if (now < next_check_) return values_;
    next_check_ = now + .5;
    if (!path_.empty()) read_file();
    keys_ = load_keys((std::filesystem::path(P(values_["data_dir"].get<std::string>())) / "manual_keys.csv").u8string());
    return values_;
}

void ServiceSettings::read_file() {
    std::ifstream in(P(path_), std::ios::binary);
    if (!in) return;
    const json data = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), nullptr, false);
    if (!data.is_object()) return;   // (Python: an unreadable or non-object file leaves everything as it was)
    auto has = [&](const char* name) { return data.contains(name); };
    try {
        if (has("playback_mode") && data["playback_mode"].is_string() && (data["playback_mode"] == "simultaneous" || data["playback_mode"] == "sequential")) values_["playback_mode"] = data["playback_mode"];
        for (const auto& [name, kind] : {std::pair<const char*, const char*>{"playback_engine", "ambe"}, {"ralcwi_playback_engine", "ralcwi"}})
            if (has(name) && data[name].is_string() && engine_known(kind, data[name].get<std::string>())) values_[name] = data[name];
        for (const char* name : kBooleans) if (has(name) && data[name].is_boolean()) values_[name] = data[name];
        for (const char* name : kListen) if (has(name)) values_[name] = ao::field_value(one(name, data[name]), name);
        if (has("agc_speed")) values_["agc_speed"] = ao::clean_speed(data["agc_speed"]);
        if (has("ralcwi_model_path") && data["ralcwi_model_path"].is_string()) values_["ralcwi_model_path"] = data["ralcwi_model_path"];
        if (has("speaker_device") && data["speaker_device"].is_string()) values_["speaker_device"] = data["speaker_device"];
        if (has("radio_input_device") && data["radio_input_device"].is_string()) values_["radio_input_device"] = data["radio_input_device"];
        if (has("radio_input_frequency") && is_int_not_bool(data["radio_input_frequency"]) && data["radio_input_frequency"].get<long long>() >= 0) values_["radio_input_frequency"] = data["radio_input_frequency"];
        if (has("radio_input_channel") && data["radio_input_channel"].is_string() && (data["radio_input_channel"] == "raw" || data["radio_input_channel"] == "processed")) values_["radio_input_channel"] = data["radio_input_channel"];
        const std::pair<const char*, std::pair<double, double>> ranges[] = {{"volume", {0, 2}}, {"crc_min_percent", {0, 100}}};
        for (const auto& [name, range] : ranges)
            if (has(name) && data[name].is_boolean()) {   // Python takes a bool for a number: min(hi, max(lo, True)) is True, max(lo, False) is lo (0)
                values_[name] = data[name].get<bool>() ? json(true) : json(static_cast<long long>(range.first));
            } else if (has(name) && data[name].is_number()) {
                const double x = data[name].get<double>();
                if (data[name].is_number_integer()) values_[name] = static_cast<long long>(std::min(range.second, std::max(range.first, x)));
                else values_[name] = std::min(range.second, std::max(range.first, x));
            }
        const json threshold = has("playback_quality_min_percent") ? data["playback_quality_min_percent"] : has("crc_min_percent") ? data["crc_min_percent"] : json(nullptr);
        if (threshold.is_number() && !threshold.is_boolean() && std::isfinite(threshold.get<double>())) {
            const double x = threshold.get<double>();
            if (threshold.is_number_integer()) values_["playback_quality_min_percent"] = static_cast<long long>(std::min(100.0, std::max(0.0, x)));
            else values_["playback_quality_min_percent"] = std::min(100.0, std::max(0.0, x));
        }
        if (has("record_crc_min_percent")) values_["record_crc_min_percent"] = ao::field_value(one("record_crc_min_percent", data["record_crc_min_percent"]), "record_crc_min_percent");
        if (has("max_recordings")) values_["max_recordings"] = ao::field_value(one("max_recordings", data["max_recordings"]), "max_recordings");
        for (const char* name : kFrequencySets) if (has(name)) values_[name] = sorted_set(data[name]);
        if (has("priority_duck_percent")) values_["priority_duck_percent"] = ao::field_value(one("priority_duck_percent", data["priority_duck_percent"]), "priority_duck_percent");
        if (has("max_playback_channels")) values_["max_playback_channels"] = ao::field_value(one("max_playback_channels", data["max_playback_channels"]), "max_playback_channels");
        if (has("playback_buffer_frames")) values_["playback_buffer_frames"] = ao::field_value(one("playback_buffer_frames", data["playback_buffer_frames"]), "playback_buffer_frames");
        if (has("min_recording_seconds") && data["min_recording_seconds"].is_number() && std::isfinite(data["min_recording_seconds"].get<double>()))
            values_["min_recording_seconds"] = ao::field_value(one("min_recording_seconds", data["min_recording_seconds"]), "min_recording_seconds");
        if (has("data_dir") && data["data_dir"].is_string() && !data["data_dir"].get<std::string>().empty())
            values_["data_dir"] = restore_data_dir(data["data_dir"].get<std::string>(), repo_root_, has("data_dir_mode") && data["data_dir_mode"].is_string() ? data["data_dir_mode"].get<std::string>() : std::string());
        if (has("frequencies") && data["frequencies"].is_object()) values_["frequencies"] = data["frequencies"];
        if (has("channel_codecs") && data["channel_codecs"].is_object()) values_["channel_codecs"] = data["channel_codecs"];
    } catch (const std::exception&) {
        // as Python: a ValueError / TypeError ends this read; what was set before stays
    }
}

int ServiceSettings::key_for(const json& quality, int channel_id) const {
    auto text_of = [](const json& v) { return v.is_string() ? v.get<std::string>() : v.dump(); };
    const std::string csm = quality.contains("csm") ? text_of(quality["csm"]) : std::string();
    const bool trusted = (!quality.contains("crc_ok") || (quality["crc_ok"].is_boolean() ? quality["crc_ok"].get<bool>() : true)) && (!quality.contains("parity_ok") || (quality["parity_ok"].is_boolean() ? quality["parity_ok"].get<bool>() : true));
    std::string user;
    if (trusted && quality.contains("sacch") && quality["sacch"].is_object() && quality["sacch"].contains("UserCode")) user = text_of(quality["sacch"]["UserCode"]);
    const json& frequencies = values_.contains("frequencies") ? values_["frequencies"] : json::object();
    const auto f = frequencies.find(std::to_string(channel_id));
    const std::string frequency = f == frequencies.end() ? "0" : text_of(*f);
    if (const auto it = keys_.by_csm.find(csm); it != keys_.by_csm.end()) return it->second;
    if (const auto it = keys_.by_user.find(user); it != keys_.by_user.end()) return it->second;
    if (const auto it = keys_.by_frequency.find(frequency); it != keys_.by_frequency.end()) return it->second;
    return 0;
}

}  // namespace audio
}  // namespace t98
