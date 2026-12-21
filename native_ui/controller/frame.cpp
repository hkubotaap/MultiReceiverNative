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
#include "frame.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace t98 {
using nlohmann::json;

namespace {

void put_u16(std::string& s, std::uint16_t v) { s.push_back(static_cast<char>(v & 255)); s.push_back(static_cast<char>(v >> 8)); }
void put_u32(std::string& s, std::uint32_t v) { put_u16(s, v & 0xFFFF); put_u16(s, static_cast<std::uint16_t>(v >> 16)); }
void put_f32(std::string& s, float v) { std::uint32_t b; std::memcpy(&b, &v, 4); put_u32(s, b); }
void put_f64(std::string& s, double v) { std::uint64_t b; std::memcpy(&b, &v, 8); put_u32(s, static_cast<std::uint32_t>(b)); put_u32(s, static_cast<std::uint32_t>(b >> 32)); }

// _text(value, size): UTF-8 padded with NULs; the Python raises when it does not fit or holds a NUL
bool put_text(std::string& s, const std::string& value, std::size_t size) {
    if (value.size() >= size || value.find('\0') != std::string::npos) return false;
    s += value;
    s.append(size - value.size(), '\0');
    return true;
}

// format_secret_key(key).zfill(5): "series-code" (code zero-padded to 5) or the code; false for a key the Python rejects
bool formatted_key(const json& key, std::string& out) {
    if (!key.is_number_integer()) return false;
    const long long value = key.get<long long>();
    constexpr long long kMax = (15LL << 15) | 32767;
    if (value < 0 || value > kMax || (value && !(value & 32767))) return false;
    const long long series = value >> 15, code = value & 32767;
    char buf[32];
    if (series) std::snprintf(buf, sizeof buf, "%lld-%05lld", series, code);
    else std::snprintf(buf, sizeof buf, "%lld", code);
    out = buf;
    if (out.size() < 5) out.insert(0, 5 - out.size(), '0');
    return true;
}

bool as_text(const json& v, std::string& out) {
    if (!v.is_string()) return false;
    out = v.get<std::string>();
    return true;
}

// half precision (IEEE 754 binary16) to float
float half_to_float(std::uint16_t h) {
    const std::uint32_t sign = (h & 0x8000u) << 16;
    std::uint32_t exponent = (h >> 10) & 0x1Fu, mantissa = h & 0x3FFu, bits;
    if (exponent == 0) {
        if (mantissa == 0) bits = sign;
        else {   // subnormal: normalise
            exponent = 127 - 15 + 1;
            while (!(mantissa & 0x400u)) { mantissa <<= 1; --exponent; }
            mantissa &= 0x3FFu;
            bits = sign | (exponent << 23) | (mantissa << 13);
        }
    } else if (exponent == 31) {
        bits = sign | 0x7F800000u | (mantissa << 13);
    } else {
        bits = sign | ((exponent + 127 - 15) << 23) | (mantissa << 13);
    }
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

// base64.b64decode(text, validate=True)
bool base64_decode(const std::string& text, std::string& out) {
    static const std::string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    if (text.size() % 4 != 0) return false;
    out.clear();
    for (std::size_t i = 0; i < text.size(); i += 4) {
        int value[4], pad = 0;
        for (int k = 0; k < 4; ++k) {
            const char c = text[i + k];
            if (c == '=') {
                if (i + 4 != text.size() || k < 2) return false;   // padding only at the end, at most two
                value[k] = 0;
                ++pad;
            } else {
                if (pad) return false;
                const auto at = alphabet.find(c);
                if (at == std::string::npos) return false;
                value[k] = static_cast<int>(at);
            }
        }
        const std::uint32_t triple = (value[0] << 18) | (value[1] << 12) | (value[2] << 6) | value[3];
        out.push_back(static_cast<char>((triple >> 16) & 255));
        if (pad < 2) out.push_back(static_cast<char>((triple >> 8) & 255));
        if (pad < 1) out.push_back(static_cast<char>(triple & 255));
    }
    return true;
}

constexpr std::size_t kHeaderSize = 40, kMetaSize = 44, kCellSize = 28, kDetailSize = 1 + 8 + 4 * 256;

}  // namespace

std::optional<DisplayCell> cell_from_channel(const ChannelView& channel, double now, double wall_now, bool call_stat_verified) {
    const json empty = json::object();
    const json& sacch = (channel.sacch.is_object() && !channel.sacch.empty()) ? channel.sacch : empty;
    const bool has_sacch = !sacch.empty();
    DisplayCell cell;
    cell.receiving = channel.rx_status == "OPEN";
    bool playing = channel.playback_active && now - channel.playback_updated_at < 1.5;
    const bool key_wait = channel.audio_status == "Key required" || channel.audio_status == "Replaying from start";
    bool encrypted = (sacch.contains("CallStat") && sacch["CallStat"] == 1) || key_wait;
    std::uint8_t mode = Open;
    if (channel.audio_status.is_string()) {
        const std::string& a = channel.audio_status.get_ref<const std::string&>();
        if (a == "Data") mode = Data;
        else if (a == "DQPSK") mode = Dqpsk;
        else if (a == "UNKNOWN") mode = Unknown;
        else if (a == "Playing") mode = Voice;
        else if (a == "Key required") mode = Key;
        else if (a == "CRC muted") mode = Muted;
        else if (a == "Key mismatch") mode = Mismatch;
        else if (a == "Excluded") mode = Excluded;
        else if (a == "Call state pending") mode = Pending;
        else if (a == "Replaying from start") mode = Replaying;
    }
    if (cell.receiving && (mode == Unknown || mode == Dqpsk)) {
        playing = false;
        encrypted = false;
    } else if (cell.receiving && channel.protocol_status == "Sync Burst") {
        mode = Control;
        if (!playing) encrypted = false;
    }
    if (playing && !(cell.receiving && (mode == Unknown || mode == Dqpsk))) mode = Voice;
    cell.playing = playing;
    cell.encrypted = encrypted;
    double crc = -1.0;
    if (!channel.crc_percent.is_null()) {
        if (!channel.crc_percent.is_number()) return std::nullopt;
        crc = channel.crc_percent.get<double>();
    }
    cell.crc = static_cast<float>(crc);
    cell.mode = mode;
    const json one = 1;
    const json& stat = sacch.contains("CallStat") ? sacch["CallStat"] : json(0);
    std::string stat_text;
    if (stat == 0) stat_text = call_stat_verified ? "平文" : "平文?";
    else if (stat == one) stat_text = "秘話";
    else if (stat.is_string()) stat_text = stat.get<std::string>();
    else stat_text = stat.dump();
    std::string sacch_text = "SACCH --";
    if (has_sacch) {
        const json zero = 0;
        const json& user = sacch.contains("UserCode") ? sacch["UserCode"] : zero;
        const json& maker = sacch.contains("MakerCode") ? sacch["MakerCode"] : zero;
        if (!user.is_number_integer() || !maker.is_number_integer()) return std::nullopt;
        char buf[96];
        std::snprintf(buf, sizeof buf, "UC %03lld  MK %03lld  ", user.get<long long>(), maker.get<long long>());
        sacch_text = std::string(buf) + stat_text;
    }
    DisplayDetails details;
    std::string secret_key_text, secret_status;
    if (!as_text(channel.protocol_status, details.protocol) || !as_text(channel.audio_status, details.audio) ||
        !as_text(channel.secret_status, secret_status) || !formatted_key(channel.secret_key, secret_key_text))
        return std::nullopt;
    details.secret = "key=" + secret_key_text + " | " + secret_status;
    details.sacch = sacch_text;
    details.age = std::max(0.0, wall_now - channel.last_update);
    cell.details = details;
    if (sacch.contains("UserCode")) {
        if (!sacch["UserCode"].is_number_integer()) return std::nullopt;
        cell.user = static_cast<std::uint16_t>(sacch["UserCode"].get<long long>());
    }
    if (sacch.contains("MakerCode")) {
        if (!sacch["MakerCode"].is_number_integer()) return std::nullopt;
        cell.maker = static_cast<std::uint16_t>(sacch["MakerCode"].get<long long>());
    }
    if (!channel.csm.is_null() && !(channel.csm.is_string() && channel.csm.get_ref<const std::string&>().empty())) {
        if (!as_text(channel.csm, cell.csm)) return std::nullopt;
    }
    return cell;
}

bool decode_spectrum(const json& state, std::vector<float>& db, double& center, double& rate) {
    const auto bins = state.find("bins");
    const auto centre = state.find("center_hz");
    const auto rate_it = state.find("rate");
    if (bins == state.end() || !bins->is_string() || centre == state.end() || !centre->is_number() || rate_it == state.end() ||
        !rate_it->is_number())
        return false;
    std::string raw;
    if (!base64_decode(bins->get<std::string>(), raw) || raw.size() % 2 != 0) return false;
    const std::size_t count = raw.size() / 2;
    if (count < 16 || count > 65536) return false;
    db.resize(count);
    for (std::size_t i = 0; i < count; ++i) {
        const auto* p = reinterpret_cast<const unsigned char*>(raw.data()) + 2 * i;
        db[i] = half_to_float(static_cast<std::uint16_t>(p[0] | (p[1] << 8)));
        if (!std::isfinite(db[i])) return false;
    }
    center = centre->get<double>();
    rate = rate_it->get<double>();
    return rate > 0;
}

std::optional<DisplayFrame> frame_from_aggregator(const Aggregator& aggregator, const std::vector<DisplayChannel>& channels,
                                                  double seconds, double now, double wall_now, bool call_stat_verified,
                                                  const std::optional<std::pair<double, double>>& no_spectrum) {
    DisplayFrame frame;
    frame.seconds = seconds;
    if (aggregator.spectrum.is_null()) {
        if (!no_spectrum) return std::nullopt;
        frame.spectrum.assign(4096, -120.0f);
        frame.center = no_spectrum->first;
        frame.rate = no_spectrum->second;
    } else if (!decode_spectrum(aggregator.spectrum, frame.spectrum, frame.center, frame.rate)) {
        return std::nullopt;
    }
    for (const auto& channel : channels) {
        const auto found = aggregator.channels.find(channel.slot);
        if (found == aggregator.channels.end()) { frame.cells.emplace_back(); continue; }
        auto cell = cell_from_channel(found->second, now, wall_now, call_stat_verified);
        if (!cell) return std::nullopt;
        frame.cells.push_back(*cell);
    }
    return frame;
}

std::optional<std::string> encode_snapshot(const std::vector<DisplayChannel>& channels, const DisplayFrame& frame) {
    const std::size_t bins = frame.spectrum.size();
    if (channels.empty() || channels.size() > 512 || frame.cells.size() != channels.size() || bins < 16 || bins > 65536)
        return std::nullopt;
    if (!std::isfinite(frame.seconds) || frame.seconds < 0 || !std::isfinite(frame.center) || frame.center <= 0 ||
        !std::isfinite(frame.rate) || frame.rate <= 0)
        return std::nullopt;
    for (float v : frame.spectrum)
        if (!std::isfinite(v)) return std::nullopt;
    std::string out;
    out.append("T98UI001", 8);
    put_u16(out, 3);
    put_u16(out, static_cast<std::uint16_t>(channels.size()));
    put_u32(out, static_cast<std::uint32_t>(bins));
    put_u32(out, 1);
    put_u32(out, 0);
    put_f64(out, frame.center);
    put_f64(out, frame.rate);
    for (const auto& c : channels) {
        if (c.slot < 1 || c.slot > 65535 || c.number < 1 || c.number > 65535 || !std::isfinite(c.frequency) || c.frequency <= 0)
            return std::nullopt;
        put_u16(out, static_cast<std::uint16_t>(c.slot));
        put_u16(out, static_cast<std::uint16_t>(c.number));
        if (!put_text(out, c.group, 32)) return std::nullopt;
        put_f64(out, c.frequency);
    }
    put_f64(out, frame.seconds);
    for (const auto& cell : frame.cells) {
        if (cell.mode > Excluded || !std::isfinite(cell.crc) || !(cell.crc == -1.0f || (cell.crc >= 0 && cell.crc <= 100))) return std::nullopt;
        out.push_back(cell.receiving ? 1 : 0);
        out.push_back(cell.playing ? 1 : 0);
        out.push_back(static_cast<char>(cell.mode));
        out.push_back(cell.encrypted ? 1 : 0);
        put_f32(out, cell.crc);
        put_u16(out, cell.user);
        put_u16(out, cell.maker);
        if (!put_text(out, cell.csm, 16)) return std::nullopt;
        const bool has = cell.details.has_value();
        if (has && (!std::isfinite(cell.details->age) || cell.details->age < 0)) return std::nullopt;
        out.push_back(has ? 1 : 0);
        put_f64(out, has ? cell.details->age : 0.0);
        const std::string empty;
        for (const std::string* field : {has ? &cell.details->protocol : &empty, has ? &cell.details->audio : &empty,
                                        has ? &cell.details->secret : &empty, has ? &cell.details->sacch : &empty})
            if (!put_text(out, *field, 256)) return std::nullopt;
    }
    for (float v : frame.spectrum) put_f32(out, v);
    return out;
}

bool read_snapshot_channels(const std::string& s, std::vector<DisplayChannel>& channels, double& center, double& rate) {
    if (s.size() < kHeaderSize || s.compare(0, 8, "T98UI001") != 0) return false;
    const auto* p = reinterpret_cast<const unsigned char*>(s.data());
    const unsigned count = static_cast<unsigned>(p[10] | (p[11] << 8));
    if (s.size() < kHeaderSize + count * kMetaSize) return false;
    std::memcpy(&center, p + 24, 8);
    std::memcpy(&rate, p + 32, 8);
    channels.clear();
    for (unsigned i = 0; i < count; ++i) {
        const unsigned char* m = p + kHeaderSize + i * kMetaSize;
        DisplayChannel c;
        c.slot = m[0] | (m[1] << 8);
        c.number = m[2] | (m[3] << 8);
        c.group.assign(reinterpret_cast<const char*>(m + 4), strnlen(reinterpret_cast<const char*>(m + 4), 32));
        std::memcpy(&c.frequency, m + 36, 8);
        channels.push_back(c);
    }
    return true;
}

std::vector<std::size_t> snapshot_age_offsets(std::size_t channel_count) {
    std::vector<std::size_t> offsets;
    const std::size_t cells = kHeaderSize + channel_count * kMetaSize + 8;
    for (std::size_t i = 0; i < channel_count; ++i) offsets.push_back(cells + i * (kCellSize + kDetailSize) + kCellSize + 1);
    return offsets;
}

}  // namespace t98
