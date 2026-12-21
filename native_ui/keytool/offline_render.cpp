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
#include "offline_render.hpp"

#include <algorithm>
#include <cstring>
#include <fstream>
#include <iterator>

#include "u8fs.hpp"

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

namespace {
constexpr long long kMaxFilledFrames = 12;
constexpr double kFrameSeconds = 0.08, kRecoveredSameCallSeconds = 1.1;

bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}
bool option(const json& options, const char* name, bool fallback) {
    const auto it = options.find(name);
    return it == options.end() ? fallback : truthy(*it);
}
// int(x or 0) of a JSON value
long long python_int(const json& v) {
    if (v.is_null()) return 0;
    if (v.is_boolean()) return v.get<bool>() ? 1 : 0;
    if (v.is_number_integer()) return v.get<long long>();
    if (v.is_number()) return static_cast<long long>(v.get<double>());
    return 0;
}
}  // namespace

RawRecording read_raw(const std::string& path) {
    RawRecording out;
    std::ifstream in(P(path), std::ios::binary);
    if (!in) { out.error = "cannot open"; return out; }
    const std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    const std::string magic = data.substr(0, 8);
    std::size_t header = 0;
    if (magic == "T98RAW03") header = 52;
    else if (magic == "T98RAW02") header = 48;
    else if (magic == "T98RAW01") header = 32;
    else { out.error = "not a T98RAW file (bad magic)"; return out; }
    if (data.size() < header) { out.error = "truncated header"; return out; }
    if (magic == "T98RAW03" && data.size() > 49) { const unsigned char v = static_cast<unsigned char>(data[49]); out.codec = v == 0 ? "ambe2" : v == 1 ? "ralcwi" : v == 2 ? "tokuder" : "unknown"; }
    if (out.codec != "ambe2" && out.codec != "ralcwi") { out.error = "unsupported codec: " + out.codec; return out; }
    std::int64_t freq = 0;
    std::uint32_t blocks = 0, payload = 0;
    std::memcpy(&freq, data.data() + 8, 8);
    if (header >= 32) { std::memcpy(&blocks, data.data() + 24, 4); std::memcpy(&payload, data.data() + 28, 4); }
    if (payload != 9 || blocks < 1) { out.error = "unexpected layout: " + std::to_string(blocks) + "x" + std::to_string(payload); return out; }
    out.frequency = freq;
    out.blocks_per_frame = static_cast<int>(blocks);
    if (magic != "T98RAW01") {
        std::string field = data.substr(32, 16);
        field = field.substr(0, field.find('\0'));
        const auto a = field.find_first_not_of(" \t\r\n\f\v"), b = field.find_last_not_of(" \t\r\n\f\v");
        out.csm = a == std::string::npos ? std::string() : field.substr(a, b - a + 1);
    }
    if (magic == "T98RAW03") { const unsigned char f = static_cast<unsigned char>(data[48]); out.secret = f == 2 ? std::optional<bool>(true) : f == 1 ? std::optional<bool>(false) : std::nullopt; }
    const std::size_t frame_bytes = static_cast<std::size_t>(blocks) * 9;
    for (std::size_t at = header; at + frame_bytes <= data.size(); at += frame_bytes) out.frames.push_back(data.substr(at, frame_bytes));
    return out;
}

std::optional<std::vector<json>> load_edu_rows(const std::string& path) {
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return std::nullopt;
    std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);
    std::vector<json> rows;
    std::string line;
    for (std::size_t i = 0; i <= text.size(); ++i) {
        if (i == text.size() || text[i] == '\n' || text[i] == '\r') {
            if (!line.empty()) {
                json row = json::parse(line, nullptr, false);
                if (!row.is_discarded() && row.is_object()) {
                    const auto type = row.find("type"), f = row.find("F");
                    if (type != row.end() && type->is_string() && type->get<std::string>() == "frame" && f != row.end() && ((f->is_number() && f->get<double>() == 1) || (f->is_boolean() && f->get<bool>()))) rows.push_back(std::move(row));
                }
                line.clear();
            }
            continue;
        }
        line.push_back(text[i]);
    }
    return rows;
}

long long max_frames(std::size_t frames, const std::optional<std::vector<json>>& rows) {
    if (!rows || rows->size() != frames) return static_cast<long long>(frames);
    long long filled = 0, recovered = 0;
    for (const auto& row : *rows) {
        const auto m = row.find("missed");
        filled += std::min<long long>(kMaxFilledFrames, m == row.end() ? 0 : python_int(*m));
        const auto r = row.find("recovered");
        recovered += r != row.end() && truthy(*r);
    }
    return static_cast<long long>(frames) + filled + recovered + 1;
}

OfflineRender::OfflineRender(std::vector<std::string> frames, std::optional<std::vector<json>> rows, long long key, json options, std::optional<bool> secret, audio::RalcwiModels* models, bool ralcwi)
    : frames_(std::move(frames)), rows_(std::move(rows)), key_(key), options_(std::move(options)), secret_(secret) {
    if (ralcwi) ralcwi_ = std::make_unique<audio::RalcwiCallPlayback>(models);
    if (rows_ && rows_->size() != frames_.size()) rows_.reset();   // not aligned: no per-frame quality
}

// the packet of one frame (offline_render._packet)
static audio::VoiceBurst make_packet(std::size_t index, const std::string& payload, const json* row, std::optional<bool> secret, bool ralcwi) {
    audio::VoiceBurst packet;
    packet.sequence = static_cast<std::uint32_t>(index);
    packet.channel_id = 1;
    packet.key_id = 0;
    packet.burst_index = static_cast<std::uint32_t>(index);
    packet.payload_format = 1;   // VOICE_FORMAT_RAW_3600
    packet.payload = payload;
    json quality = json::object();
    if (!row) {
        quality = {{"crc_ok", true}, {"parity_ok", true}, {"mode", 3}};
        packet.call_stat = secret && *secret ? 1 : 0;
    } else {
        const json empty = json::object();
        const auto rich_it = row->find("rich"), sacch_it = row->find("sacch");
        const json& rich = rich_it != row->end() && truthy(*rich_it) && rich_it->is_object() ? *rich_it : empty;
        const json& sacch = sacch_it != row->end() && truthy(*sacch_it) && sacch_it->is_object() ? *sacch_it : empty;
        const auto crc = sacch.find("crcOK"), parity = rich.find("parityOK"), mode = rich.find("M"), missed = row->find("missed");
        quality["crc_ok"] = crc == sacch.end() ? true : truthy(*crc);
        quality["parity_ok"] = parity == rich.end() ? true : truthy(*parity);
        quality["mode"] = mode == rich.end() ? json(3) : *mode;
        quality["missed"] = missed == row->end() ? 0 : python_int(*missed);
        const auto codec = row->find("codec");
        if (codec != row->end() && truthy(*codec)) quality["codec"] = *codec;
        const auto soft = row->find("soft_fec");
        if (soft != row->end() && truthy(*soft)) quality["soft_fec"] = *soft;
        const auto bits = row->find("soft_bits");
        if (bits != row->end() && bits->is_string()) quality["soft_bits"] = *bits;
        const auto recovered = row->find("recovered");
        if (recovered != row->end() && truthy(*recovered)) quality["recovered"] = true;
        const auto stat = sacch.find("callStat");
        packet.call_stat = static_cast<std::uint8_t>(secret ? (*secret ? 1 : 0) : (stat == sacch.end() ? 0 : python_int(*stat)));
    }
    if (ralcwi && !quality.contains("codec")) quality["codec"] = "ralcwi";   // the header names the codec even when the edu row does not
    packet.quality = quality;
    return packet;
}

bool OfflineRender::next(std::size_t frames, Piece& out, std::string* error) {
    out = {};
    if (finished_) return false;
    const bool hq = option(options_, "hq_resampler", true);
    const std::size_t limit = std::max<std::size_t>(1, frames);
    std::size_t emitted = 0;   // chunks (decode calls and fills) emitted into this piece, as len(out8) counts them
    auto emit = [&](const std::vector<std::int16_t>& pcm) {
        if (pcm.empty()) return;
        out.pcm8.insert(out.pcm8.end(), pcm.begin(), pcm.end());
        const auto up = upsampler_.upsample(pcm, hq);
        out.pcm48.insert(out.pcm48.end(), up.begin(), up.end());
        ++emitted;
    };
    for (; index_ < frames_.size(); ) {
        const std::size_t i = index_++;
        if (frames_[i].size() != 36) continue;
        audio::VoiceBurst packet = make_packet(i, frames_[i], rows_ ? &(*rows_)[i] : nullptr, secret_, ralcwi_ != nullptr);
        // gate_recovered: a recovered burst plays only with flywheel_recovery; the dropped ones go back into the next burst's lost count
        const double now = static_cast<double>(i) * kFrameSeconds;
        json quality = *packet.quality;
        const auto rec = quality.find("recovered");
        if (rec != quality.end() && truthy(*rec)) {
            if (!option(options_, "flywheel_recovery", true)) {
                const long long missed = python_int(quality.value("missed", json(0)));
                unplayed_ = {(has_unplayed_ ? unplayed_.first : 0) + 1 + missed, now};
                has_unplayed_ = true;
                continue;
            }
        } else if (has_unplayed_) {
            has_unplayed_ = false;
            if (now - unplayed_.second <= kRecoveredSameCallSeconds) {
                quality["missed"] = std::min<long long>(kMaxFilledFrames, python_int(quality.value("missed", json(0))) + unplayed_.first);
                packet.quality = quality;
            }
        }
        if (ralcwi_) {   // RALCWI consumes the packet's lost-burst count itself: no separate concealment
            const audio::RalcwiOutput decoded = ralcwi_->decode(packet, options_);
            emit(decoded.pcm);
            if (emitted >= limit) return true;
            continue;
        }
        if (option(options_, "fill_lost_frames", true)) {
            const long long missed = std::min<long long>(kMaxFilledFrames, python_int(packet.quality->value("missed", json(0))));
            if (missed) emit(decoder_.conceal_missing(missed, options_));
        }
        audio::DecodedBurst decoded;
        std::string why;
        if (!decoder_.decode(packet, key_, options_, decoded, &why)) { if (error) *error = why.empty() ? "このバーストは復号できません（未対応の形式）" : why; finished_ = true; return !out.pcm8.empty(); }
        emit(decoded.pcm);
        if (emitted >= limit) return true;
    }
    finished_ = true;
    return !out.pcm8.empty();
}

}  // namespace keytool
}  // namespace t98
