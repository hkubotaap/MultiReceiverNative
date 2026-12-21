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
#include "aggregator.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>

namespace t98 {
using nlohmann::json;

namespace {

std::uint16_t u16(const unsigned char* p) { return static_cast<std::uint16_t>(p[0] | (p[1] << 8)); }
std::uint32_t u32(const unsigned char* p) { return u16(p) | (static_cast<std::uint32_t>(u16(p + 2)) << 16); }
std::uint64_t u64(const unsigned char* p) { return u32(p) | (static_cast<std::uint64_t>(u32(p + 4)) << 32); }

constexpr std::size_t kHeader = 24;   // struct "<HHIQHHI"
constexpr std::uint16_t kVersion = 1, kTypeStatus = 3;

// Python truthiness of a JSON value
bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number_integer()) return v.get<long long>() != 0;
    if (v.is_number_float()) return v.get<double>() != 0.0;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    return !v.empty();
}

bool is_number(const json& v) { return v.is_number(); }   // int or float, not bool

// float(value) as Python reads it: a number, a bool, or numeric text; anything else is an error
bool python_float(const json& v, double& out) {
    if (v.is_boolean()) { out = v.get<bool>() ? 1.0 : 0.0; return true; }
    if (v.is_number()) { out = v.get<double>(); return true; }
    if (!v.is_string()) return false;
    std::string s = v.get<std::string>(), plain;
    std::size_t a = 0, b = s.size();
    while (a < b && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
    while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
    s = s.substr(a, b - a);
    for (std::size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '_') {
            if (!(i > 0 && std::isdigit(static_cast<unsigned char>(s[i - 1])) && i + 1 < s.size() && std::isdigit(static_cast<unsigned char>(s[i + 1])))) return false;
            continue;
        }
        plain += s[i];
    }
    std::string lower = plain;
    std::transform(lower.begin(), lower.end(), lower.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    std::size_t sign = (!lower.empty() && (lower[0] == '+' || lower[0] == '-')) ? 1 : 0;
    const std::string rest = lower.substr(sign);
    if (rest == "inf" || rest == "infinity") { out = (sign && lower[0] == '-') ? -INFINITY : INFINITY; return true; }
    if (rest == "nan") { out = NAN; return true; }
    char* end = nullptr;
    out = std::strtod(plain.c_str(), &end);
    return !plain.empty() && end == plain.c_str() + plain.size() && plain.find_first_of("xXpP") == std::string::npos;
}

// int(text) for a JSON object key
bool python_int(const std::string& original, int& out) {
    std::size_t a = 0, b = original.size();
    while (a < b && std::isspace(static_cast<unsigned char>(original[a]))) ++a;
    while (b > a && std::isspace(static_cast<unsigned char>(original[b - 1]))) --b;
    std::string s = original.substr(a, b - a);
    bool negative = false;
    std::size_t i = 0;
    if (i < s.size() && (s[i] == '+' || s[i] == '-')) negative = s[i++] == '-';
    long long value = 0;
    int digits = 0;
    bool last_underscore = false;
    for (; i < s.size(); ++i) {
        if (s[i] == '_') {
            if (!digits || last_underscore) return false;
            last_underscore = true;
            continue;
        }
        if (!std::isdigit(static_cast<unsigned char>(s[i]))) return false;
        last_underscore = false;
        ++digits;
        value = value * 10 + (s[i] - '0');
        if (value > 1000000000LL) return false;   // far beyond any channel id
    }
    if (!digits || last_underscore) return false;
    out = static_cast<int>(negative ? -value : value);
    return true;
}

// reception_quality.validated_snapshot: the snapshot as it was sent, or nothing
std::optional<json> validated_snapshot(const json& value) {
    static const char* const counts[] = {"received", "lost", "loss_unknown", "voice", "fec_bad", "unknown", "fec_unknown", "max_gap_ms"};
    if (!value.is_object()) return std::nullopt;
    const auto session = value.find("session");
    if (session == value.end() || !session->is_string() || session->get_ref<const std::string&>().empty()) return std::nullopt;
    for (const char* key : counts) {
        const auto it = value.find(key);
        if (it == value.end() || !it->is_number_integer() || it->get<long long>() < 0) return std::nullopt;
    }
    if (value["fec_bad"].get<long long>() > value["voice"].get<long long>() ||
        value["loss_unknown"].get<long long>() > value["received"].get<long long>())
        return std::nullopt;
    for (const char* key : {"started", "updated"}) {
        const auto it = value.find(key);
        if (it == value.end() || !it->is_number() || !std::isfinite(it->get<double>())) return std::nullopt;
    }
    if (value["updated"].get<double>() < value["started"].get<double>()) return std::nullopt;
    const auto csm = value.find("csm");
    if (csm == value.end() || !csm->is_string()) return std::nullopt;
    return value;
}

// core.rf.hackrf_gain.HackRFGains(lna, vga, amp) plus the "auto" flag the aggregator checks
bool valid_hackrf_gain(const json& state) {
    auto gain_ok = [&](const char* key, double maximum, double step) {
        const auto it = state.find(key);
        if (it == state.end() || !it->is_number()) return false;
        const double v = it->get<double>();
        if (!std::isfinite(v) || v < 0 || v > maximum) return false;
        return std::fmod(v, step) == 0.0;
    };
    if (!gain_ok("lna_gain", 40, 8) || !gain_ok("vga_gain", 62, 2)) return false;
    const auto amp = state.find("amp");
    const auto automatic = state.find("auto");
    return amp != state.end() && amp->is_boolean() && automatic != state.end() && automatic->is_boolean();
}

}  // namespace

std::string source_process_name(std::uint16_t source) {
    switch (source) {
    case SourceProtocol: return "protocol";
    case SourceAudio: return "audio";
    case SourceSecret: return "secret";
    case SourceRf: return "backend";
    default: return "";
    }
}

bool decode_status_packet(const std::string& bytes, StatusPacket& out, std::string* error) {
    auto fail = [&](const char* why) { if (error) *error = why; return false; };
    if (bytes.size() < kHeader) return fail("Status packet is shorter than the header size.");
    const auto* p = reinterpret_cast<const unsigned char*>(bytes.data());
    if (u16(p) != kVersion) return fail("Unsupported message version");
    if (u16(p + 2) != kTypeStatus) return fail("Unsupported message type");
    if (bytes.size() - kHeader != u32(p + 20)) return fail("Status payload size mismatch.");
    out.sequence = u32(p + 4);
    out.monotonic_ns = u64(p + 8);
    out.source = u16(p + 16);
    out.channel_id = u16(p + 18);
    out.payload = bytes.substr(kHeader);
    return true;
}

ProcessView* Aggregator::process_by_name(const std::string& name) {
    for (auto& view : process_views)
        if (view.name == name) return &view;
    return nullptr;
}

bool Aggregator::apply_service_payload(std::uint16_t source, const json& payload) {
    const auto event = payload.find("event");
    if (event == payload.end() || *event != "service_metrics") return false;
    const std::string name = source_process_name(source);
    if (name.empty()) return false;
    ProcessView* view = process_by_name(name);
    if (!view) return false;
    const json summary = payload.contains("summary") ? payload["summary"] : json("");
    if (view->detail == summary) return false;
    view->detail = summary;
    return true;
}

namespace {
// object.get(key, current) then "changed" when it differs, as every field of _apply_status_payload does
bool assign(json& field, const json& payload, const char* key) {
    const auto it = payload.find(key);
    if (it == payload.end() || field == *it) return false;
    field = *it;
    return true;
}
}  // namespace

bool Aggregator::apply_status_payload(std::uint16_t source, int channel_id, const json& payload, double now, double wall) {
    const auto event = payload.find("event");
    if (event == payload.end() || *event != "channel_state") return false;
    auto found = channels.find(channel_id);
    if (found == channels.end()) {
        found = channels.emplace(channel_id, ChannelView{}).first;
        found->second.channel_id = channel_id;
        found->second.last_update = wall;   // the dataclass's default time.time()
    }
    ChannelView& channel = found->second;
    bool changed = false;
    if (source == SourceProtocol) {
        changed |= assign(channel.rx_status, payload, "rx_status");
        changed |= assign(channel.protocol_status, payload, "protocol_status");
        changed |= assign(channel.csm, payload, "csm");
        changed |= assign(channel.sacch, payload, "sacch");
        changed |= assign(channel.protocol_debug, payload, "protocol_debug");
        const bool idle = channel.rx_status == "CLOSE" || channel.protocol_status == "Idle" || channel.protocol_status == "Sync Burst";
        if (idle) {
            if (channel.audio_status != "Idle") { channel.audio_status = "Idle"; changed = true; }
            if (channel.secret_status != "Idle") { channel.secret_status = "Idle"; changed = true; }
        }
    } else if (source == SourceAudio) {
        if (payload.contains("reception_quality")) {
            if (auto snapshot = validated_snapshot(payload["reception_quality"])) {
                const json& previous = channel.reception_quality;
                if (previous.is_null() || (*snapshot)["updated"].get<double>() >= previous["updated"].get<double>()) {
                    channel.reception_quality = *snapshot;
                    changed = true;
                }
            }
        }
        if (payload.contains("playback_active")) {
            channel.playback_active = truthy(payload["playback_active"]);
            channel.playback_updated_at = now;
            changed = true;
        }
        if (payload.contains("crc_percent")) {
            const json& value = payload["crc_percent"];
            if (value.is_null()) channel.crc_percent = nullptr;
            else {
                double number = 0;
                if (python_float(value, number)) channel.crc_percent = std::max(0.0, std::min(100.0, number));
            }
            changed = true;
        }
        changed |= assign(channel.audio_status, payload, "audio_status");
        changed |= assign(channel.audio_debug, payload, "audio_debug");
        changed |= assign(channel.secret_status, payload, "secret_status");
        changed |= assign(channel.secret_key, payload, "secret_key");
    } else if (source == SourceSecret) {
        changed |= assign(channel.secret_status, payload, "secret_status");
        changed |= assign(channel.secret_key, payload, "secret_key");
        const auto keys = payload.find("secret_cache_keys");
        if (keys != payload.end() && keys->is_array() && channel.secret_cache_keys != *keys) {
            channel.secret_cache_keys = *keys;
            changed = true;
        }
    } else if (source == SourceRf) {
        changed |= assign(channel.rf_debug, payload, "rf_debug");
    }
    if (changed) channel.last_update = wall;
    return changed;
}

bool Aggregator::apply_packet(const StatusPacket& packet, double now, double wall) {
    const json payload = json::parse(packet.payload, nullptr, false);
    if (!payload.is_object()) return false;
    const bool rf = packet.source == SourceRf;
    const bool rf0 = rf && packet.channel_id == 0;
    auto object_at = [&](const char* key) { const auto it = payload.find(key); return it != payload.end() && it->is_object(); };

    if (rf && object_at("dqpsk")) {
        const json& state = payload["dqpsk"];
        const auto frequency = state.find("frequency_hz");
        if (frequency != state.end() && frequency->is_number() && frequency->get<double>() > 0) {
            const auto ordered = nlohmann::ordered_json::parse(packet.payload, nullptr, false)["dqpsk"];   // the keys stay in the order they were sent
            for (auto& entry : dqpsk)
                if (entry.first.get<double>() == frequency->get<double>()) { entry.second = ordered; return true; }
            dqpsk.emplace_back(*frequency, ordered);
            return true;
        }
        return false;
    }
    if (rf0 && object_at("iq_capture")) { iq_capture = payload["iq_capture"]; return true; }
    if (packet.channel_id == 0 && object_at("timing")) {
        const std::string name = source_process_name(packet.source);
        if (!name.empty()) timing[name] = {now, payload["timing"]};
        return false;
    }
    if (rf0 && object_at("spectrum")) { spectrum = payload["spectrum"]; return false; }
    if (rf0 && object_at("unknown_signals")) {
        std::map<int, double> marked;
        for (const auto& item : payload["unknown_signals"].items()) {
            int key = 0;
            double value = 0;
            if (!python_int(item.key(), key) || !python_float(item.value(), value)) continue;
            marked[key] = value;
        }
        unknown_signals = std::move(marked);
        unknown_signals_at = now;
        return false;
    }
    if (rf0 && object_at("rf_network")) { rf_network = payload["rf_network"]; return true; }
    if (rf0 && object_at("freq_error")) {
        const json& state = payload["freq_error"];
        for (const char* key : {"estimate_hz", "applied_hz", "suggested_hz", "spread_hz", "channels", "samples"}) {
            const auto it = state.find(key);
            if (it == state.end() || !is_number(*it)) return false;
        }
        const bool changed = state != freq_error;
        freq_error = state;
        return changed;
    }
    if (rf && object_at("eye")) {
        ++eye_serial;
        eye[packet.channel_id] = {eye_serial, payload["eye"]};
        return false;
    }
    if (rf0 && object_at("gain_state")) {
        const bool changed = payload["gain_state"] != gain_state;
        gain_state = payload["gain_state"];
        return changed;
    }
    if (rf0 && object_at("hackrf_gain")) {
        const json& state = payload["hackrf_gain"];
        if (!valid_hackrf_gain(state)) return false;
        const bool changed = state != hackrf_gain;
        hackrf_gain = state;
        return changed;
    }
    bool changed = apply_service_payload(packet.source, payload);
    changed = apply_status_payload(packet.source, packet.channel_id, payload, now, wall) || changed;
    return changed;
}

bool Aggregator::note_report(std::uint16_t source) {
    ProcessView* view = process_by_name(source_process_name(source));
    if (view && (view->state == "STARTING" || view->state == "STALLED")) {
        view->state = "RUNNING";
        view->silent_seconds = 0.0;
        return true;
    }
    return false;
}

json Aggregator::dump() const {
    json out = json::object();
    json channel_map = json::object();
    for (const auto& [id, c] : channels) {
        channel_map[std::to_string(id)] = {
            {"channel_id", c.channel_id}, {"rx_status", c.rx_status}, {"protocol_status", c.protocol_status},
            {"audio_status", c.audio_status}, {"secret_status", c.secret_status}, {"secret_key", c.secret_key},
            {"secret_cache_keys", c.secret_cache_keys}, {"rf_debug", c.rf_debug}, {"protocol_debug", c.protocol_debug},
            {"audio_debug", c.audio_debug}, {"csm", c.csm}, {"sacch", c.sacch}, {"last_update", c.last_update},
            {"crc_percent", c.crc_percent}, {"playback_active", c.playback_active},
            {"playback_updated_at", c.playback_updated_at}, {"signal_db", c.signal_db},
            {"reception_quality", c.reception_quality}};
    }
    out["channels"] = channel_map;
    out["hackrf_gain"] = hackrf_gain;
    out["gain_state"] = gain_state;
    out["rf_network"] = rf_network;
    out["spectrum"] = spectrum;
    out["freq_error"] = freq_error;
    out["iq_capture"] = iq_capture;
    out["eye_serial"] = eye_serial;
    json eye_map = json::object();
    for (const auto& [id, item] : eye) eye_map[std::to_string(id)] = json::array({item.first, item.second});
    out["eye"] = eye_map;
    json dq = json::array();
    for (const auto& entry : dqpsk) dq.push_back(json::array({entry.first, json::parse(entry.second.dump())}));
    out["dqpsk"] = dq;
    json unknown = json::object();
    for (const auto& [id, db] : unknown_signals) unknown[std::to_string(id)] = db;
    out["unknown_signals"] = unknown;
    out["unknown_signals_at"] = unknown_signals_at;
    json timing_map = json::object();
    for (const auto& [name, item] : timing) timing_map[name] = json::array({item.first, item.second});
    out["timing"] = timing_map;
    json views = json::array();
    for (const auto& v : process_views)
        views.push_back({{"name", v.name}, {"state", v.state}, {"detail", v.detail}, {"silent_seconds", v.silent_seconds},
                         {"pid", v.pid ? json(*v.pid) : json(nullptr)}});
    out["process_views"] = views;
    return out;
}

}  // namespace t98
