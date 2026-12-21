/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "secret_replay.hpp"

#include <algorithm>

#include "audio_options.hpp"
#include "call_recording.hpp"   // valid_secret_key

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
bool truthy(const json& options, const char* key, bool fallback) {
    const auto it = options.find(key);
    if (it == options.end()) return fallback;
    if (it->is_boolean()) return it->get<bool>();
    if (it->is_number()) return it->get<double>() != 0;
    if (it->is_string()) return !it->get<std::string>().empty();
    return !(it->is_null() || it->empty());
}
}  // namespace

SecretReplayCall::SecretReplayCall(int channel, long long session, double agc_gain) : channel_id(channel), session_id(session), agc_gain_(agc_gain) {}

bool SecretReplayCall::buffered() const { return truthy(options, kLiveBufferOption, false); }

bool SecretReplayCall::playable(double now, int prefill_frames, double flush_seconds) {
    if (has_output()) return true;
    if (!ready()) return false;
    if (!buffered()) return true;
    if (!primed && (queued() >= prefill_frames || finished || now - last_append_at >= flush_seconds)) primed = true;
    return primed;
}

void SecretReplayCall::append(const VoiceBurst& packet, const json& new_options, double now) {
    if (closed || finished) return;
    history_.push_back(packet);
    ++written_;
    options = new_options;
    last_append_at = now;
}

void SecretReplayCall::set_key(long long value) {
    if (value > 0 && valid_secret_key(value)) key = value;
}

void SecretReplayCall::close() {
    if (closed) return;
    closed = true;
    pending_out_.clear();
    history_.clear();
    decoder_.reset();
}

std::string SecretReplayCall::next_piece() {
    if (closed) return {};
    if (!pending_out_.empty()) { std::string piece = std::move(pending_out_.front()); pending_out_.pop_front(); return piece; }
    if (!ready()) return {};
    VoiceBurst packet = std::move(history_.front());
    history_.pop_front();
    ++read_count_;
    return render(packet);
}

std::string SecretReplayCall::render(const VoiceBurst& packet) {
    if (!decoder_) { decoder_ = std::make_unique<AmbeCall>(agc_gain_); decoder_->set_secret(true); }
    DecodedBurst decoded;
    std::string error;
    if (!decoder_->takes(packet) || !decoder_->decode(packet, key, options, decoded, &error)) return std::string(7680, '\0');   // keeps the call's timing
    const bool hq = truthy(options, "hq_resampler", true);
    long long missed = 0;
    if (truthy(options, kLiveBufferOption, false) && truthy(options, "fill_lost_frames", true)) {
        const auto quality = packet.quality ? packet.quality->find("missed") : json::const_iterator();
        if (packet.quality && quality != packet.quality->end() && !quality->is_null()) {
            const auto n = audio_options::py_int(*quality);
            if (n) missed = std::min(kMaxFilledFrames, std::max(0LL, *n));
        }
    }
    if (!missed) return bytes(upsampler_.upsample(decoded.pcm, hq));
    // As the live path: the lost bursts play before this one, one 80 ms piece per speaker pass; the resampler carries its history, so in playing order.
    const std::string fill = bytes(upsampler_.upsample(decoder_->conceal_missing(missed, options), hq));
    const std::string rendered = bytes(upsampler_.upsample(decoded.pcm, hq));
    size_t size = fill.size() / static_cast<size_t>(missed);
    size -= size % 2;
    std::vector<std::string> pieces;
    if (size) for (long long i = 0; i < missed; ++i) pieces.push_back(fill.substr(static_cast<size_t>(i) * size, size));
    if (pieces.empty()) return rendered;
    for (size_t i = 1; i < pieces.size(); ++i) pending_out_.push_back(pieces[i]);
    pending_out_.push_back(rendered);
    return pieces[0];
}

}  // namespace audio
}  // namespace t98
