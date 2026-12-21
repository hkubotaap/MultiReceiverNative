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
#include "eye_pattern.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

extern "C" {
#include "npz_reader.h"
}

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

const double kRangeUnits = 4.5;

struct Pref { const char* key; int kind; /* 0 bool 1 int 2 str */ json fallback; long long low, high; std::vector<std::string> choices; };
const std::vector<Pref>& preferences_table() {
    static const std::vector<Pref> table = {{"only_calls", 0, true, 0, 0, {}}, {"include_idle", 0, false, 0, 0, {}}, {"persistence", 1, 60, 0, 90, {}},
                                            {"tile_width", 1, 0, 80, 640, {}}, {"tile_size", 2, "M", 0, 0, {"S", "M", "L"}}, {"keep_seconds", 1, 300, 0, 1800, {}}};
    return table;
}

std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }

std::optional<long long> parse_int(const std::string& original) {
    const auto b = original.find_first_not_of(" \t\r\n\v\f");
    if (b == std::string::npos) return std::nullopt;
    std::string s = original.substr(b, original.find_last_not_of(" \t\r\n\v\f") - b + 1);
    std::size_t i = 0;
    bool negative = false;
    if (s[i] == '+' || s[i] == '-') { negative = s[i] == '-'; ++i; }
    if (i >= s.size()) return std::nullopt;
    long long n = 0;
    bool digit_before = false;
    for (; i < s.size(); ++i) {
        if (s[i] == '_' && digit_before && i + 1 < s.size() && std::isdigit(static_cast<unsigned char>(s[i + 1]))) { digit_before = false; continue; }
        if (!std::isdigit(static_cast<unsigned char>(s[i]))) return std::nullopt;
        digit_before = true;
        if (n > 900000000000000000LL) return std::nullopt;
        n = n * 10 + (s[i] - '0');
    }
    return negative ? -n : n;
}

// base64.b64decode: characters outside the alphabet are dropped; the length must then be a multiple of four, padded with "=" at the end
bool b64decode(const std::string& text, std::string& out) {
    std::string clean;
    for (char c : text) if (std::isalnum(static_cast<unsigned char>(c)) || c == '+' || c == '/' || c == '=') clean += c;
    std::size_t pad = 0;
    while (!clean.empty() && clean.back() == '=') { clean.pop_back(); ++pad; }
    if (pad > 2 || clean.find('=') != std::string::npos || (clean.size() + pad) % 4 != 0) return false;
    unsigned int buffer = 0;
    int bits = 0;
    for (char c : clean) {
        const int v = std::isupper(static_cast<unsigned char>(c)) ? c - 'A' : std::islower(static_cast<unsigned char>(c)) ? c - 'a' + 26
                      : std::isdigit(static_cast<unsigned char>(c)) ? c - '0' + 52 : c == '+' ? 62 : 63;
        buffer = (buffer << 6) | static_cast<unsigned>(v);
        bits += 6;
        if (bits >= 8) { bits -= 8; out += static_cast<char>((buffer >> bits) & 0xff); }
    }
    return true;
}

struct Decoded { int width, height; std::string image; double open, spread, offset_hz, range; bool active; };

bool number_of(const nlohmann::json& v, double& out) {
    if (v.is_boolean()) { out = v.get<bool>() ? 1 : 0; return true; }
    if (v.is_number()) { out = v.get<double>(); return std::isfinite(out); }
    if (v.is_string()) {
        const std::string s = v.get<std::string>();
        char* end = nullptr;
        out = std::strtod(s.c_str(), &end);
        return end != s.c_str() && std::isfinite(out) && *end == 0;
    }
    return false;
}

// core.rf.eye_pattern.decode_payload
std::optional<Decoded> decode_payload(const nlohmann::json& state) {
    if (!state.is_object()) return std::nullopt;
    double w, h;
    if (!state.contains("w") || !state.contains("h") || !number_of(state["w"], w) || !number_of(state["h"], h) || !state.contains("img") || !state["img"].is_string()) return std::nullopt;
    const long long width = static_cast<long long>(w), height = static_cast<long long>(h);
    std::string raw;
    if (!b64decode(state["img"].get<std::string>(), raw)) return std::nullopt;
    if (width <= 0 || height <= 0) return std::nullopt;
    const std::size_t expected = static_cast<std::size_t>(width) * static_cast<std::size_t>(height);
    std::string image;
    if (!raw.empty() && raw[0] == 'x') {   // a zlib stream: the 2-byte header, raw deflate, the Adler-32
        if (raw.size() < 6) return std::nullopt;
        image.assign(expected, '\0');
        if (npz_inflate(reinterpret_cast<const unsigned char*>(raw.data()) + 2, raw.size() - 2, reinterpret_cast<unsigned char*>(image.data()), expected) != 0) return std::nullopt;
    } else image = raw;
    if (image.size() != expected) return std::nullopt;
    Decoded d{static_cast<int>(width), static_cast<int>(height), std::move(image), 0, 0, 0, kRangeUnits, true};
    for (const char* key : {"open", "spread", "offset_hz"}) if (!state.contains(key)) return std::nullopt;
    if (!number_of(state["open"], d.open) || !number_of(state["spread"], d.spread) || !number_of(state["offset_hz"], d.offset_hz)) return std::nullopt;
    if (state.contains("active")) {
        const auto& a = state["active"];
        d.active = a.is_null() ? false : a.is_boolean() ? a.get<bool>() : a.is_number() ? a.get<double>() != 0 : a.is_string() ? !a.get_ref<const std::string&>().empty() : !a.empty();
    }
    if (state.contains("range")) { double r; if (!number_of(state["range"], r)) return std::nullopt; d.range = r; }
    return d;
}

void put16(std::string& s, unsigned v) { s += static_cast<char>(v & 255); s += static_cast<char>((v >> 8) & 255); }
void putf(std::string& s, double v) { const float f = static_cast<float>(v); char b[4]; std::memcpy(b, &f, 4); s.append(b, 4); }

}  // namespace

std::map<int, std::pair<std::string, std::int64_t>> EyePattern::eye_labels(const EyeEnv& env) const {
    std::map<int, std::pair<std::string, std::int64_t>> out;
    for (const auto& [slot, frequency] : env.raster) {
        const auto label = env.labels.find(slot);
        out[slot - 1] = {label == env.labels.end() ? std::string() : label->second, frequency};
    }
    return out;
}

std::string EyePattern::raster_key(const EyeEnv& env) const {
    std::vector<std::int64_t> ordered;
    for (const auto& [slot, f] : env.raster) ordered.push_back(f);
    std::sort(ordered.begin(), ordered.end());
    return ordered.empty() ? "none" : std::to_string(ordered[0]) + "_" + std::to_string(ordered.size());
}

nlohmann::json EyePattern::preference(const EyeEnv& env, const std::string& key) const {
    for (const auto& p : preferences_table()) {
        if (key != p.key) continue;
        const nlohmann::json value = env.preferences->get(std::string("eye/") + key, nlohmann::json::parse(p.fallback.dump()));
        if (p.kind == 0) {
            if (value.is_boolean()) return value;
            const std::string t = lower(python_str(value));
            return t == "true" || t == "1";
        }
        if (p.kind == 1) {
            const auto n = parse_int(python_str(value));
            return n ? nlohmann::json(*n) : nlohmann::json::parse(p.fallback.dump());
        }
        if (value.is_string() && std::find(p.choices.begin(), p.choices.end(), value.get<std::string>()) != p.choices.end()) return value;
        return nlohmann::json::parse(p.fallback.dump());
    }
    return nullptr;
}

std::vector<int> EyePattern::selection(const EyeEnv& env) const {
    const auto labels = eye_labels(env);
    std::vector<int> all;
    for (const auto& [index, label] : labels) all.push_back(index);
    const nlohmann::json value = env.preferences->get("eye/channels/" + raster_key(env), nullptr);
    if (value.is_null()) return all;   // every channel until the user chooses
    std::set<int> chosen;
    const std::string text = python_str(value);
    std::size_t start = 0;
    while (true) {
        const auto comma = text.find(',', start);
        const std::string part = text.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
        if (!part.empty()) {
            const auto n = parse_int(part);
            if (!n) return all;
            chosen.insert(static_cast<int>(*n));
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    std::vector<int> out;
    for (int c : chosen) if (labels.count(c)) out.push_back(c);
    return out;
}

std::string EyePattern::source(const EyeEnv& env) const {
    if (env.state != "running" && env.state != "starting") return "stopped";
    const std::string mode = python_str(env.preferences->get("rf_mode", "local"));
    if (mode == "server") return "server";
    return "ok";   // a client in frame format is never active here: the native controller starts local sessions only
}

json EyePattern::status(const EyeEnv& env) const {
    if (!open) return {{"open", false}};
    json out = {{"open", true}, {"source", source(env)}, {"selection", selection(env)}};
    json labels = json::array();
    for (const auto& [index, entry] : eye_labels(env)) labels.push_back(json::array({index, entry.first, entry.second}));
    out["labels"] = labels;
    out["keep_choices"] = json::array({json::array({"1分", 60}), json::array({"5分", 300}), json::array({"30分", 1800}), json::array({"消さない", 0})});
    for (const auto& p : preferences_table()) out[p.key] = json::parse(preference(env, p.key).dump());
    return out;
}

void EyePattern::session_started() {
    pending_ = true;
    calls_.reset();
    seen_.clear();
}

void EyePattern::apply(const nlohmann::json& request, const EyeEnv& env, const std::map<int, std::pair<long, nlohmann::json>>& eyes, std::string* packet_body) {
    std::vector<std::pair<std::string, nlohmann::json>> changes;
    for (const auto& p : preferences_table()) {
        const auto it = request.find(p.key);
        if (it == request.end()) continue;
        const bool bad = p.kind == 0 ? !it->is_boolean()
                         : p.kind == 1 ? (!it->is_number_integer() || it->get<long long>() < p.low || it->get<long long>() > p.high)
                                       : !(it->is_string() && std::find(p.choices.begin(), p.choices.end(), it->get<std::string>()) != p.choices.end());
        if (bad) throw std::runtime_error("Invalid eye pattern setting");
        changes.emplace_back(p.key, *it);
    }
    const auto opened = request.find("open"), selected = request.find("selection");
    if (opened != request.end() && !opened->is_null() && !opened->is_boolean()) throw std::runtime_error("Invalid eye pattern setting");
    std::vector<int> chosen;
    const bool has_selection = selected != request.end() && !selected->is_null();
    if (has_selection) {
        const auto labels = eye_labels(env);
        if (!selected->is_array()) throw std::runtime_error("Invalid eye pattern channels");
        for (const auto& i : *selected) {
            if (!i.is_number_integer() || !labels.count(static_cast<int>(i.get<long long>()))) throw std::runtime_error("Invalid eye pattern channels");
            chosen.push_back(static_cast<int>(i.get<long long>()));
        }
    }
    for (const auto& [key, value] : changes) env.preferences->set("eye/" + key, value);
    if (has_selection) {
        std::set<int> unique(chosen.begin(), chosen.end());
        std::string text;
        for (int i : unique) text += (text.empty() ? "" : ",") + std::to_string(i);
        env.preferences->set("eye/channels/" + raster_key(env), text);
    }
    const bool include_idle_changed = std::any_of(changes.begin(), changes.end(), [](const auto& c) { return c.first == "include_idle"; });
    const bool has_open = opened != request.end() && !opened->is_null();
    if (has_open) {
        if (opened->get<bool>() && !open) { seen_.clear(); calls_.reset(); }
        open = opened->get<bool>();
    }
    if (has_open || has_selection || include_idle_changed) {
        pending_ = true;
        if (const auto body = tick(env, eyes); body && packet_body) *packet_body = *body;
    }
}

std::optional<std::string> EyePattern::tick(const EyeEnv& env, const std::map<int, std::pair<long, nlohmann::json>>& eyes) {
    const std::string src = source(env);
    if (pending_ && src == "ok") {
        std::vector<int> wanted_channels;
        bool include_idle = false;
        if (open) { wanted_channels = selection(env); include_idle = preference(env, "include_idle").get<bool>(); }
        if (env.has_supervisor && env.set_eye_channels && env.set_eye_channels(std::vector<double>(wanted_channels.begin(), wanted_channels.end()), include_idle)) pending_ = false;
    }
    if (!open || src != "ok" || env.state != "running") return std::nullopt;
    const std::vector<int> chosen = selection(env);
    const std::set<int> chosen_set(chosen.begin(), chosen.end());
    std::string records;
    int record_count = 0;
    for (const auto& [index, entry] : eyes) {
        const auto seen = seen_.find(index);
        if (seen != seen_.end() && seen->second == entry.first) continue;
        seen_[index] = entry.first;
        const auto decoded = decode_payload(entry.second);
        if (!decoded || !chosen_set.count(index)) continue;
        put16(records, static_cast<unsigned>(index));
        put16(records, static_cast<unsigned>(decoded->width));
        put16(records, static_cast<unsigned>(decoded->height));
        putf(records, decoded->open);
        putf(records, decoded->spread);
        putf(records, decoded->offset_hz);
        putf(records, decoded->range);
        records += static_cast<char>(decoded->active ? 1 : 0);
        records += decoded->image;
        ++record_count;
    }
    std::vector<int> calls;
    for (const auto& [slot, receiving] : env.receiving) if (receiving) calls.push_back(slot - 1);
    std::sort(calls.begin(), calls.end());
    if (record_count == 0 && calls_ && *calls_ == calls) return std::nullopt;
    calls_ = calls;
    std::string body;
    body += static_cast<char>(1);
    put16(body, static_cast<unsigned>(calls.size()));
    for (int c : calls) put16(body, static_cast<unsigned>(c));
    put16(body, static_cast<unsigned>(record_count));
    return body + records;
}

}  // namespace t98
