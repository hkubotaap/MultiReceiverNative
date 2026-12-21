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
#include "audio_options.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <set>
#include <stdexcept>

#include "preferences.hpp"
#include "u8fs.hpp"
#include "watchers.hpp"

namespace t98 {
namespace audio_options {
namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

namespace {

struct Field { const char* name; const char* label; double low, high; int decimals; bool float_high; double fallback; };
const Field kFields[] = {
    {"playback_quality_min_percent", "再生する音声有効率", 0, 100, 0, false, 85},
    {"playback_buffer_frames", "再生前にためるフレーム数", 1, 16, 0, false, 4},
    {"max_playback_channels", "同時に再生するch数の上限", 0, 97, 0, false, 2},
    {"min_recording_seconds", "最短録音時間", 0, 3600, 1, true, 1.0},
    {"record_crc_min_percent", "録音するCRC成功率", 0, 100, 0, false, 50},
    {"max_recordings", "同時録音数の上限", 0, 97, 0, false, 4},
    {"agc_target_db", "揃える音量", -40, -6, 0, false, -18},
    {"agc_max_boost_db", "最大の持ち上げ", 0, 30, 0, false, 21},
    {"agc_floor_db", "声と判定する下限", -70, -20, 0, false, -40},
    {"listen_gain_db", "固定ゲイン", -12, 24, 0, false, 0},
    {"listen_noise_percent", "ノイズ除去", 0, 100, 0, false, 0},
    {"listen_low_cut_hz", "低音カット", 0, 800, 0, false, 0},
    {"listen_high_cut_hz", "高音カット", 1500, 4000, 0, false, 4000},
    {"listen_clarity_db", "声の明瞭さ", 0, 12, 0, false, 0},
    {"listen_compression", "強弱の圧縮", 0, 100, 0, false, 0},
    {"priority_duck_percent", "優先CH通話中の他CH音量", 0, 100, 0, false, 25},
    {"notify_cooldown_seconds", "同じ相手の再通知まで", 0, 3600, 0, false, 60},
    {"health_freq_hz", "周波数のずれ", 0, 5000, 0, false, 300},
    {"health_quiet_minutes", "交信が途絶えたまま", 0, 1440, 0, false, 0},
};
const std::set<std::string> kListen = {"agc_target_db", "agc_max_boost_db", "agc_floor_db", "listen_gain_db", "listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"};
const std::set<std::string> kOptIn = {"ralcwi_soft_fec", "ai_denoise", "ralcwi_pitch_preview", "ralcwi_synth", "record_frame_bits", "rich_undefined_as_voice", "secret_live_buffer"};
const std::pair<const char*, const char*> kSounds[] = {{"information", "情報（従来の通知音）"}, {"default", "Windows標準"}, {"warning", "警告"}, {"error", "エラー"}, {"question", "問い合わせ"}, {"custom", "WAVファイル"}};
const char* const kCategories[] = {"call", "health", "quality", "perf", "stopped"};

const Field* find_field(const std::string& name) {
    for (const auto& f : kFields) if (name == f.name) return &f;
    return nullptr;
}

bool is_sound(const std::string& kind) { for (const auto& s : kSounds) if (kind == s.first) return true; return false; }

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

long long clamp(long long v, long long lo, long long hi) { return std::min(hi, std::max(lo, v)); }

// a stored number, or the default when it is a bool or not an int (_int_value)
long long int_value(const json* v, long long fallback) { return v && v->is_number_integer() ? v->get<long long>() : fallback; }

const json* get(const Json& values, const std::string& key) {
    const auto it = values.find(key);
    return it == values.end() ? nullptr : &*it;
}

// the normalisers of core.audio.recordings (a bool gives `bool_value`, a value int() cannot read gives `fallback`)
long long normalised(const json* v, long long lo, long long hi, long long bool_value, long long fallback) {
    if (!v) return fallback;
    if (v->is_boolean()) return bool_value;
    const auto n = py_int(*v);
    return n ? clamp(*n, lo, hi) : fallback;
}

double listen_clean(const Field& f, const json* raw) {
    if (!raw || raw->is_boolean() || !raw->is_number()) return f.fallback;
    const double x = raw->get<double>();
    if (!std::isfinite(x)) return f.fallback;
    return std::min(f.high, std::max(f.low, std::nearbyint(x)));
}

double seconds_value(const json* v) {
    if (!v || v->is_boolean()) return 0.0;
    double x = 0;
    if (v->is_number()) x = v->get<double>();
    else if (v->is_string()) {
        std::string t = strip(v->get<std::string>());
        t.erase(std::remove(t.begin(), t.end(), '_'), t.end());
        char* end = nullptr;
        if (t.empty()) return 0.0;
        x = std::strtod(t.c_str(), &end);
        if (end == t.c_str() || *end != 0) return 0.0;
    } else return 0.0;
    return std::isfinite(x) ? std::min(3600.0, std::max(0.0, x)) : 0.0;
}

std::string text_of(const Json& values, const char* key) {   // ','.join(map(str, values.get(key, [])))
    const auto it = values.find(key);
    std::string out;
    if (it == values.end()) return out;
    if (it->is_array()) {
        bool first = true;
        for (const auto& item : *it) { if (!first) out += ","; first = false; out += python_str(nlohmann::json::parse(item.dump())); }
    } else if (it->is_string()) {
        bool first = true;
        const std::string s = it->get<std::string>();
        for (std::size_t i = 0; i < s.size();) {   // each character (UTF-8 aware)
            std::size_t n = 1;
            while (i + n < s.size() && (static_cast<unsigned char>(s[i + n]) & 0xC0) == 0x80) ++n;
            if (!first) out += ",";
            first = false;
            out += s.substr(i, n);
            i += n;
        }
    }
    return out;
}

std::string join(const std::vector<std::string>& v, const char* sep) { std::string o; for (std::size_t i = 0; i < v.size(); ++i) o += (i ? sep : "") + v[i]; return o; }

}  // namespace

std::optional<long long> py_int(const json& value) {
    if (value.is_boolean()) return value.get<bool>() ? 1 : 0;
    if (value.is_number_integer()) return value.get<long long>();
    if (value.is_number_unsigned()) return static_cast<long long>(std::min<unsigned long long>(value.get<unsigned long long>(), 9000000000000000000ULL));
    if (value.is_number_float()) {
        const double x = value.get<double>();
        if (!std::isfinite(x)) return std::nullopt;
        return static_cast<long long>(std::max(-9e18, std::min(9e18, std::trunc(x))));
    }
    if (value.is_string()) {
        std::string t = strip(value.get<std::string>());
        std::string digits;
        std::size_t i = 0;
        if (i < t.size() && (t[i] == '+' || t[i] == '-')) digits += t[i++];
        bool previous_digit = false, any = false;
        for (; i < t.size(); ++i) {
            if (t[i] >= '0' && t[i] <= '9') { digits += t[i]; previous_digit = any = true; }
            else if (t[i] == '_' && previous_digit && i + 1 < t.size()) previous_digit = false;
            else return std::nullopt;
        }
        if (!any || !previous_digit) return std::nullopt;
        errno = 0;
        const long long n = std::strtoll(digits.c_str(), nullptr, 10);
        return errno == ERANGE ? (digits[0] == '-' ? -9000000000000000000LL : 9000000000000000000LL) : n;
    }
    return std::nullopt;
}

bool py_truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number_integer() || v.is_number_unsigned()) return v.get<double>() != 0;
    if (v.is_number_float()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    return !v.empty();
}

const std::vector<std::string>& check_names() {
    static const std::vector<std::string> names = {"voice_output", "speaker_agc", "ralcwi_decode", "ralcwi_fec", "ralcwi_soft_fec", "ralcwi_short_conceal", "noise_suppression", "crc_concealment",
        "fill_lost_frames", "secret_live_buffer", "rich_undefined_as_voice", "hq_resampler", "ambe_high_band_shelf", "soft_voice_fec", "pitch_plc", "flywheel_recovery", "ai_denoise", "recording",
        "record_frame_bits", "ralcwi_synth", "ralcwi_pitch_preview"};
    return names;
}

bool check_value(const Json& values, const std::string& name) {
    const json* v = get(values, name);
    if (!v) return !kOptIn.count(name);
    if (name == "record_frame_bits" && !v->is_boolean()) return false;
    return py_truthy(*v);
}

Json check_enabled(const Json& values) {
    const bool native = check_value(values, "ralcwi_decode");
    Json enabled = Json::object();
    for (const auto& name : check_names()) enabled[name] = true;
    enabled["record_frame_bits"] = check_value(values, "recording");
    for (const char* n : {"ralcwi_synth", "ralcwi_pitch_preview"}) enabled[n] = !native;
    for (const char* n : {"ralcwi_fec", "ralcwi_short_conceal"}) enabled[n] = native;
    enabled["ralcwi_soft_fec"] = native && check_value(values, "ralcwi_fec");
    return enabled;
}

bool is_field(const std::string& name) { return find_field(name) != nullptr; }

const std::vector<std::string>& field_names() {
    static std::vector<std::string> names;
    if (names.empty()) for (const auto& f : kFields) names.push_back(f.name);
    return names;
}

Json field_value(const Json& values, const std::string& name) {
    const Field& f = *find_field(name);
    const json* v = get(values, name);
    if (kListen.count(name)) return static_cast<long long>(listen_clean(f, v));
    if (name == "playback_quality_min_percent") {
        const json* value = v ? v : get(values, "crc_min_percent");
        return clamp(int_value(value, 85), 0, 100);
    }
    if (name == "playback_buffer_frames") return normalised(v, 1, 16, 4, 4);
    if (name == "max_playback_channels") return normalised(v, 0, 97, 0, v ? 0 : 2);   // maximum_recordings: 0 for what int() cannot read
    if (name == "min_recording_seconds") return v ? seconds_value(v) : 1.0;
    if (name == "record_crc_min_percent") return v ? normalised(v, 0, 100, 0, 0) : 50;
    if (name == "max_recordings") return normalised(v, 0, 97, 0, v ? 0 : 4);
    if (name == "priority_duck_percent") return normalised(v, 0, 100, 25, 25);
    return int_value(v, static_cast<long long>(f.fallback));   // notify_cooldown_seconds, health_freq_hz, health_quiet_minutes
}

Json parse_field(const std::string& name, const json& value) {
    const Field& f = *find_field(name);
    if (value.is_boolean() || !value.is_number()) throw std::runtime_error("Invalid number");
    double x = value.get<double>();
    if (f.decimals == 0) {
        if (!std::isfinite(x) || x != std::trunc(x)) throw std::runtime_error("Invalid number");
    } else {
        char text[64];
        std::snprintf(text, sizeof text, "%.*f", f.decimals, x);
        x = std::strtod(text, nullptr);
    }
    if (!(f.low <= x && x <= f.high)) {
        char range[96];
        if (f.float_high) std::snprintf(range, sizeof range, "%g〜%.1f", f.low, f.high);
        else std::snprintf(range, sizeof range, "%g〜%g", f.low, f.high);
        throw std::runtime_error(std::string(f.label) + " は " + range + " の範囲で指定してください。");
    }
    return f.decimals == 0 ? Json(static_cast<long long>(x)) : Json(x);
}

std::string playback_buffer_text(long long frames) {
    return "再生開始まで約 " + std::to_string(frames * 80) + " ms" + (frames == 4 ? "（標準）" : "");
}

std::pair<std::string, std::string> notify_lists(const Json& values) {
    const auto csms = parse_csm_list(text_of(values, "notify_csms"));
    const auto codes = parse_user_codes(text_of(values, "notify_user_codes"));
    std::vector<std::string> code_text;
    for (auto c : codes) code_text.push_back(std::to_string(c));
    return {join(csms, ", "), join(code_text, ", ")};
}

std::string clean_speed(const json& raw) {
    if (raw.is_string() && (raw == "slow" || raw == "normal" || raw == "fast")) return raw.get<std::string>();
    return "normal";
}

Json listen_extras(const Json& values) {
    const json* v = get(values, "agc_speed");
    return {{"agc_speed", clean_speed(v ? *v : json(nullptr))}, {"agc_speeds", Json::array({Json::array({"slow", "遅"}), Json::array({"normal", "標準"}), Json::array({"fast", "速"})})},
            {"off_at_maximum", Json::array({"listen_high_cut_hz"})}};
}

const std::vector<std::string>& tone_keys() {
    static const std::vector<std::string> keys = {"listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"};
    return keys;
}

bool is_category(const std::string& name) { for (const char* c : kCategories) if (name == c) return true; return false; }

std::pair<std::string, std::string> sound_keys(const std::string& category) {
    if (!is_category(category)) throw std::runtime_error("通知の種類が不正です。");
    if (category == "call") return {"notify_sound_kind", "notify_sound_file"};
    return {"notify_sound_kind_" + category, "notify_sound_file_" + category};
}

namespace {
std::string clean_path(const json* v) {
    if (!v || !v->is_string()) return "";
    const std::string s = v->get<std::string>();
    return s.find('\0') != std::string::npos ? "" : s;
}

std::optional<std::pair<std::string, std::string>> entry_sound(const Json& values, const std::string& entry) {
    const json* saved = get(values, "notify_entry_sounds");
    if (!saved || !saved->is_object()) return std::nullopt;
    const auto item = saved->find(entry);
    if (item == saved->end() || !item->is_object()) return std::nullopt;
    const auto kind = item->find("kind");
    const std::string path = clean_path(item->contains("file") ? &(*item)["file"] : nullptr);
    if (item->contains("file") && !(*item)["file"].is_string()) { /* a non-string path is dropped */ }
    if (kind == item->end() || !kind->is_string() || !is_sound(kind->get<std::string>()) || (kind->get<std::string>() == "custom" && path.empty())) return std::nullopt;
    return std::make_pair(kind->get<std::string>(), path);
}
}  // namespace

std::pair<std::string, std::string> notification_sound(const Json& values, const std::string& category, const std::vector<std::string>& entries) {
    for (const auto& entry : entries) if (const auto found = entry_sound(values, entry)) return *found;
    const auto [kind_key, file_key] = sound_keys(category);
    const json* kind_raw = get(values, kind_key);
    const std::string path = clean_path(get(values, file_key));
    const bool kind_ok = kind_raw && kind_raw->is_string() && is_sound(kind_raw->get<std::string>());
    std::string kind = kind_ok ? kind_raw->get<std::string>() : "";
    if (category != "call" && (!kind_ok || (kind == "custom" && path.empty()))) return notification_sound(values, "call");
    if (!kind_ok || (kind == "custom" && path.empty())) kind = "information";
    return {kind, path};
}

Json notification_entries(const Json& values) {
    const auto [csms, codes] = notify_lists(values);
    const json* saved = get(values, "notify_entry_sounds");
    Json rows = Json::array();
    const std::pair<const char*, std::pair<const char*, std::string>> groups[] = {{"csm", {"CSM", csms}}, {"code", {"ユーザーコード", codes}}};
    for (const auto& [prefix, label_text] : groups) {
        const std::string& text = label_text.second;
        std::size_t start = 0;
        while (start <= text.size()) {
            const auto comma = text.find(',', start);
            const std::string value = strip(text.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
            if (!value.empty()) {
                const std::string key = std::string(prefix) + ":" + value;
                const auto found = entry_sound(values, key);
                std::string path;
                if (saved && saved->is_object() && saved->contains(key) && (*saved)[key].is_object()) path = clean_path((*saved)[key].contains("file") ? &(*saved)[key]["file"] : nullptr);
                rows.push_back({{"key", key}, {"label", std::string(label_text.first) + " " + value}, {"kind", found ? found->first : std::string("inherit")}, {"file", path}});
            }
            if (comma == std::string::npos) break;
            start = comma + 1;
        }
    }
    return rows;
}

Json notification_sound_overrides(const Json& values) {
    Json result = Json::object();
    for (const char* category : {"health", "quality", "perf", "stopped"}) {
        const auto [kind_key, file_key] = sound_keys(category);
        const json* kind_raw = get(values, kind_key);
        const std::string path = clean_path(get(values, file_key));
        std::string kind = kind_raw && kind_raw->is_string() ? kind_raw->get<std::string>() : "inherit";
        if (!kind_raw) kind = "inherit";
        if (!is_sound(kind) || (kind == "custom" && path.empty())) kind = "inherit";
        result[category] = {{"kind", kind}, {"file", path}};
    }
    return result;
}

std::pair<std::string, std::string> parse_notification_sound(const json& kind, const json& filename, bool allow_inherit) {
    if (allow_inherit && kind.is_string() && kind == "inherit")
        return {"inherit", filename.is_string() && filename.get<std::string>().find('\0') == std::string::npos ? filename.get<std::string>() : std::string()};
    if (!kind.is_string() || !is_sound(kind.get<std::string>())) throw std::runtime_error("通知音の種類が不正です。");
    if (!filename.is_string() || filename.get<std::string>().find('\0') != std::string::npos || filename.get<std::string>().size() > 32767) throw std::runtime_error("通知音のファイル名が不正です。");
    const std::string k = kind.get<std::string>(), name = filename.get<std::string>();
    if (k != "custom") return {k, name};
    if (strip(name).empty()) throw std::runtime_error("通知音のWAVファイルを選んでください。");
    const char* unreadable = "通知音を読み込めません。PCM形式のWAVファイルを選んでください。";
    std::string text = name;
    if (!text.empty() && text[0] == '~' && (text.size() == 1 || text[1] == '/' || text[1] == '\\')) {
        char* home = nullptr; std::size_t n = 0; _dupenv_s(&home, &n, "USERPROFILE");
        if (home) text = std::string(home) + text.substr(1);
    }
    std::error_code ec;
    const fs::path path = fs::canonical(P(text), ec);
    if (ec) throw std::runtime_error(unreadable);
    std::string extension = U(path.extension());
    for (auto& c : extension) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    if (!fs::is_regular_file(path, ec) || extension != ".wav") throw std::runtime_error("通知音にはWAVファイルを選んでください。");
    if (path.wstring().size() + 0 > 255) throw std::runtime_error("通知音ファイルを、パスが255文字以内になる場所に置いてください。");
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error(unreadable);
    const std::string bytes((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    auto u32 = [&](std::size_t at) { return static_cast<unsigned long>(static_cast<unsigned char>(bytes[at])) | static_cast<unsigned long>(static_cast<unsigned char>(bytes[at + 1])) << 8 | static_cast<unsigned long>(static_cast<unsigned char>(bytes[at + 2])) << 16 | static_cast<unsigned long>(static_cast<unsigned char>(bytes[at + 3])) << 24; };
    auto u16 = [&](std::size_t at) { return static_cast<unsigned>(static_cast<unsigned char>(bytes[at])) | static_cast<unsigned>(static_cast<unsigned char>(bytes[at + 1])) << 8; };
    if (bytes.size() < 12 || bytes.compare(0, 4, "RIFF") != 0 || bytes.compare(8, 4, "WAVE") != 0) throw std::runtime_error(unreadable);
    std::size_t at = 12;
    bool have_format = false;
    unsigned channels = 0, bits = 0;
    while (at + 8 <= bytes.size()) {
        const std::string id = bytes.substr(at, 4);
        const unsigned long size = u32(at + 4);
        const std::size_t body = at + 8;
        if (id == "fmt ") {
            if (size < 16 || body + 16 > bytes.size() || u16(body) != 1) throw std::runtime_error(unreadable);
            channels = u16(body + 2);
            bits = u16(body + 14);
            have_format = true;
        } else if (id == "data") {
            if (!have_format || channels == 0 || bits == 0) throw std::runtime_error(unreadable);
            const unsigned width = (bits + 7) / 8;
            if (size / (channels * width) == 0 || body >= bytes.size()) throw std::runtime_error("通知音のWAVファイルに音声がありません。");
            return {k, U(path)};
        }
        at = body + size + (size & 1);
    }
    throw std::runtime_error(unreadable);
}

}  // namespace audio_options
}  // namespace t98
