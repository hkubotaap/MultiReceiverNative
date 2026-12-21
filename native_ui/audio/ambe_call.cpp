/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ambe_call.hpp"

#include <cmath>
#include <cstring>
#include <mutex>

extern "C" {
#include "ambe2.h"
}

#include "audio_options.hpp"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
const unsigned char kTables[] = {
#include "playback_tables.inc"
};

const json& tables() {
    static const json t = json::parse(std::string(reinterpret_cast<const char*>(kTables), sizeof kTables));
    return t;
}

// BLAS ddot for the pitch estimate's windows (core.audio.listening_dsp borrows NumPy's); a plain sequential sum
double dot32(int n, const double* x, int incx, const double* y, int incy) {
    double sum = 0;
    for (int i = 0; i < n; ++i) sum += x[static_cast<long>(i) * incx] * y[static_cast<long>(i) * incy];
    return sum;
}

const T98PlaybackCodec& codec() {
    static T98PlaybackCodec c;
    static std::once_flag once;
    std::call_once(once, [] {
        std::memset(&c, 0, sizeof c);
        c.create_shelf = reinterpret_cast<void* (*)(double)>(&ambe2_create_shelf);
        c.destroy = reinterpret_cast<void (*)(void*)>(&ambe2_destroy);
        c.decode = reinterpret_cast<int (*)(void*, const uint8_t*, int, int, int, int, int, int, int16_t*, double*, void*)>(&ambe2_decode);
        c.decode_soft = reinterpret_cast<int (*)(void*, const uint8_t*, const uint8_t*, int, int, int16_t*, double*, void*)>(&ambe2_decode_soft);
        c.decode_missing = reinterpret_cast<int (*)(void*, int16_t*, double*, void*)>(&ambe2_decode_missing);
        c.fec = reinterpret_cast<int (*)(const uint8_t*, int, int, uint32_t*, int*, int*, int*)>(&ambe2_fec);
        c.get_state = reinterpret_cast<void (*)(const void*, void*)>(&ambe2_get_state);
        c.set_state = reinterpret_cast<void (*)(void*, const void*)>(&ambe2_set_state);
        c.state_size = ambe2_state_size();
        c.meta_size = static_cast<int>(sizeof(ambe2_meta));
        c.dibit_format = tables()["dibit36"].get<int>();
        c.shelf_gain[0] = tables()["shelf"][0].get<double>();
        c.shelf_gain[1] = tables()["shelf"][1].get<double>();
        c.dot = reinterpret_cast<void*>(&dot32);
        c.dot_bits = 32;
        const auto& interleave = tables()["interleave"];
        for (int i = 0; i < 72; ++i) { c.interleave[i][0] = static_cast<unsigned char>(interleave[2 * i].get<int>()); c.interleave[i][1] = static_cast<unsigned char>(interleave[2 * i + 1].get<int>()); }
        for (int i = 0; i < 49; ++i) c.t49_q[i] = static_cast<unsigned char>(tables()["t49_q"][i].get<int>());
        for (int i = 0; i < 6; ++i) c.decay_gains[i] = tables()["decay"][i].get<double>();
        c.max_filled = tables()["max_filled"].get<long long>();
    });
    return c;
}

bool finite(double v) { return std::isfinite(v); }

std::optional<long long> exact_int(const json& v) { return v.is_number_integer() ? std::optional<long long>(v.get<long long>()) : std::nullopt; }

// voice_playback._soft_fec(quality, 4): the four 9-byte codewords and the (c0, total) pairs, or nothing
bool soft_fec(const json& quality, std::string& blocks, long long totals[4]) {
    const auto it = quality.find("soft_fec");
    if (it == quality.end() || !it->is_object() || !it->contains("blocks") || !it->contains("errors")) return false;
    const json& blocks_json = (*it)["blocks"];
    const json& errors = (*it)["errors"];
    if (!blocks_json.is_string() || !errors.is_array()) return false;
    const std::string hex = blocks_json.get<std::string>();
    if (hex.size() % 2) return false;
    std::string bytes;
    for (std::size_t i = 0; i < hex.size(); i += 2) {
        auto digit = [](char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; };
        const int a = digit(hex[i]), b = digit(hex[i + 1]);
        if (a < 0 || b < 0) return false;
        bytes.push_back(static_cast<char>(a * 16 + b));
    }
    if (bytes.size() != 36 || errors.size() != 4) return false;
    for (int i = 0; i < 4; ++i) {
        const json& pair = errors[i];
        if (!pair.is_array() || pair.size() != 2) return false;
        const auto total = audio_options::py_int(pair[1]);
        if (!audio_options::py_int(pair[0]) || !total || *total <= -(1LL << 62) || *total >= (1LL << 62)) return false;
        totals[i] = *total;
    }
    blocks = bytes;
    return true;
}

bool truthy(const json& v) { return audio_options::py_truthy(v); }
bool option_bool(const json& o, const char* name, bool fallback) { const auto it = o.find(name); return it == o.end() ? fallback : truthy(*it); }
}  // namespace

std::optional<T98PlaybackOptions> playback_options(const json& options) {
    T98PlaybackOptions o;
    std::memset(&o, 0, sizeof o);
    json minimum_raw = 0;
    if (const auto it = options.find("playback_quality_min_percent"); it != options.end()) minimum_raw = *it;
    else if (const auto c = options.find("crc_min_percent"); c != options.end()) minimum_raw = *c;
    if (!truthy(minimum_raw)) minimum_raw = 0;
    double minimum = 0;
    if (minimum_raw.is_boolean()) minimum = minimum_raw.get<bool>() ? 1.0 : 0.0;
    else if (minimum_raw.is_number()) minimum = minimum_raw.get<double>();
    else return std::nullopt;   // float() of a string or object: the Python reference decides; the service treats it as not taken
    if (!finite(minimum)) return std::nullopt;
    // listening_enhance.agc_params
    const char* agc_keys[] = {"agc_target_db", "agc_max_boost_db", "agc_floor_db", "agc_speed"};
    bool any = false;
    for (const char* key : agc_keys) any = any || options.contains(key);
    double target = .12, max_gain = 11.2, floor = .01, release = .8;
    if (any) {
        auto level = [&](const char* name, double fallback) {
            const auto it = options.find(name);
            if (it == options.end() || it->is_null()) return fallback;
            return std::pow(10.0, static_cast<double>(audio_options::field_value(json{{name, *it}}, name).get<long long>()) / 20.0);
        };
        target = level("agc_target_db", .12);
        max_gain = level("agc_max_boost_db", 11.2);
        floor = level("agc_floor_db", .01);
        const auto speed = options.find("agc_speed");
        const std::string name = speed == options.end() ? "normal" : audio_options::clean_speed(*speed);
        release = name == "slow" ? 1.6 : name == "fast" ? .4 : .8;
    }
    o.listening = option_bool(options, "listen_preserve_audio", false);
    o.rich_as_voice = option_bool(options, "rich_undefined_as_voice", false);
    o.soft_voice_fec = option_bool(options, "soft_voice_fec", true);
    o.noise_suppression = option_bool(options, "noise_suppression", true);
    o.crc_concealment = option_bool(options, "crc_concealment", true);
    o.pitch_plc = option_bool(options, "pitch_plc", true);
    o.speaker_agc = option_bool(options, "speaker_agc", true);
    o.shelf = option_bool(options, "ambe_high_band_shelf", true);
    o.quality_minimum = minimum;
    o.agc_set = 1;
    const double seconds[4] = {.05, .02, release, .1};
    o.agc[0] = target; o.agc[1] = max_gain; o.agc[2] = floor;
    for (int i = 0; i < 4; ++i) o.agc[3 + i] = 1 - std::exp(-1 / (seconds[i] * 8000));
    for (double v : o.agc) if (!finite(v)) return std::nullopt;
    return o;
}

namespace {
struct PacketValues { T98PlaybackPacket q; std::string soft; };

// native_playback._reference_packet_values
bool packet_values(const VoiceBurst& p, PacketValues& v) {
    std::memset(&v.q, 0, sizeof v.q);
    json empty = json::object();
    const json& quality = p.quality ? *p.quality : empty;
    if (p.payload_format != kVoiceFormatRaw3600 || p.payload.size() != 36) return false;
    const auto codec_it = quality.find("codec");
    if (codec_it != quality.end() && !(codec_it->is_string() && *codec_it == "ambe2")) return false;
    long long mode = 3;
    if (const auto it = quality.find("mode"); it != quality.end()) { const auto m = exact_int(*it); if (!m || *m <= -(1LL << 31) || *m >= (1LL << 31)) return false; mode = *m; }
    bool known = false;
    long long missed = 0;
    if (const auto it = quality.find("missed"); it != quality.end() && !it->is_null()) {
        const auto m = exact_int(*it);
        if (!m || *m < 0 || *m >= (1LL << 62)) return false;
        known = true;
        missed = *m;
    }
    long long pending = 0;   // int(quality.get("missed", 0) or 0)
    if (const auto it = quality.find("missed"); it != quality.end() && truthy(*it)) pending = missed;
    const json* sacch = nullptr;
    if (const auto it = quality.find("sacch"); it != quality.end() && !it->is_null()) { if (!it->is_object()) return false; sacch = &*it; }
    long long totals[4] = {0, 0, 0, 0};
    std::string blocks;
    bool soft = false;
    if (const auto it = quality.find("soft_fec"); it != quality.end() && truthy(*it) && soft_fec(quality, blocks, totals)) soft = true;
    bool trusted = false;
    {   // (sacch or {}).get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES
        long long type = 0;
        bool is_number = true;
        if (sacch) if (const auto it = sacch->find("MsgType"); it != sacch->end()) { if (it->is_number()) type = static_cast<long long>(it->get<double>()), is_number = (it->is_number_integer() || it->get<double>() == std::floor(it->get<double>())); else is_number = false; }
        trusted = is_number && (type == 0 || type == 1 || type == 2);
    }
    auto flag = [&](const char* name) { const auto it = quality.find(name); return it == quality.end() ? true : truthy(*it); };
    v.q.payload = reinterpret_cast<const uint8_t*>(p.payload.data());
    v.q.call_stat = p.call_stat;
    v.q.crc = flag("crc_ok");
    v.q.parity = flag("parity_ok");
    v.q.mode = static_cast<int>(mode);
    v.q.msg_trusted = trusted;
    v.q.missed_known = known;
    v.q.missed = static_cast<uint64_t>(missed);
    v.q.pending_missed = pending;
    if (soft) {
        v.soft = blocks;
        v.q.soft = reinterpret_cast<const uint8_t*>(v.soft.data());
        for (int i = 0; i < 4; ++i) v.q.soft_totals[i] = totals[i];
    }
    return true;
}
}  // namespace

AmbeCall::AmbeCall(double agc_gain) { core_ = t98pb_create(&codec(), agc_gain); }
AmbeCall::~AmbeCall() { t98pb_destroy(core_); }

bool AmbeCall::takes(const VoiceBurst& packet) const { PacketValues v; return packet_values(packet, v); }

bool AmbeCall::decode(const VoiceBurst& packet, long long key, const json& options, DecodedBurst& out, std::string* error) {
    PacketValues v;
    const auto chosen = playback_options(options);
    if (!chosen || !packet_values(packet, v)) { if (error) *error = "not taken"; return false; }
    v.q.key = key;
    int16_t pcm[640];
    uint8_t payloads[4][7];
    int has_payloads = 0;
    const int rc = t98pb_decode(core_, &v.q, &*chosen, pcm, payloads, &has_payloads);
    if (rc != T98PB_OK) { if (error) *error = "decode failed: " + std::to_string(rc); return false; }
    out.pcm.assign(pcm, pcm + 640);
    out.payloads.reset();
    if (has_payloads) {
        std::vector<std::string> list;
        for (int i = 0; i < 4; ++i) list.emplace_back(reinterpret_cast<const char*>(payloads[i]), 7);
        out.payloads = std::move(list);
    }
    return true;
}

std::vector<std::int16_t> AmbeCall::conceal_missing(long long frames, const json& options) {
    const auto chosen = playback_options(options);
    if (!chosen) return {};
    int16_t* pcm = nullptr;
    std::size_t count = 0;
    if (t98pb_conceal(core_, frames, &*chosen, &pcm, &count) != T98PB_OK || !pcm) return {};
    std::vector<std::int16_t> out(pcm, pcm + count);
    free(pcm);
    return out;
}

std::optional<bool> AmbeCall::secret() const { const int v = t98pb_secret(core_); return v < 0 ? std::nullopt : std::optional<bool>(v != 0); }
void AmbeCall::set_secret(std::optional<bool> value) { t98pb_set_secret(core_, value ? (*value ? 1 : 0) : -1); }
std::string AmbeCall::last_reason() const { const char* r = t98pb_last_reason(core_); return r ? r : ""; }
std::vector<std::string> AmbeCall::recording_actions() const {
    const char* actions[4] = {nullptr, nullptr, nullptr, nullptr};
    const int n = t98pb_actions(core_, actions);
    std::vector<std::string> out;
    for (int i = 0; i < n && i < 4; ++i) out.push_back(actions[i] ? actions[i] : "");
    return out;
}
bool AmbeCall::fec(const VoiceBurst& packet, std::string& payloads_2450, bool& good) const {
    if (packet.payload_format != kVoiceFormatRaw3600 || packet.payload.size() != 36) return false;
    uint8_t payloads[4][7];
    int ok = 0;
    if (t98pb_fec(core_, reinterpret_cast<const uint8_t*>(packet.payload.data()), payloads, &ok) != T98PB_OK) return false;
    payloads_2450.assign(reinterpret_cast<const char*>(payloads), 28);
    good = ok != 0;
    return true;
}
void AmbeCall::agc(double& gain, double& env, double& fast_left) const { double a[3]; t98pb_agc(core_, a); gain = a[0]; env = a[1]; fast_left = a[2]; }
void AmbeCall::new_segment() { t98pb_agc_new_segment(core_); }
void AmbeCall::close_codec() { t98pb_close_codec(core_); }

}  // namespace audio
}  // namespace t98
