/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// core/audio/secret_replay.py SecretReplayCall: an encrypted call's bursts kept from its start and decoded at speaker speed once the key is known
// ("Replaying from start"). It has its own decoder, apart from the live one the recording uses, so the history is decoded in order with its own state.
// Not thread-safe: the service touches it only with the mixer's mutex held.
#pragma once
#include <deque>
#include <memory>
#include <string>
#include <vector>

#include "ambe_call.hpp"
#include "call_audio.hpp"
#include "json.hpp"
#include "voice_packets.hpp"

namespace t98 {
namespace audio {

class SecretReplayCall {
public:
    // Opt-in (audio setting secret_live_buffer): the plain calls' jitter buffer, and lost bursts are filled with concealment instead of skipped.
    static constexpr const char* kLiveBufferOption = "secret_live_buffer";
    static constexpr long long kMaxFilledFrames = 12;

    SecretReplayCall(int channel_id, long long session_id, double agc_gain);

    int channel_id;
    long long session_id;
    long long key = 0;
    bool secret = false, finished = false, pending_search = false, closed = false, primed = false;
    nlohmann::ordered_json options = nlohmann::ordered_json::object();
    double last_append_at = 0;

    long long queued() const { return written_ - read_count_; }
    bool ready() const { return !closed && secret && key > 0 && written_ > read_count_; }
    bool has_output() const { return !closed && !pending_out_.empty(); }   // rendered lost-burst pieces still waiting for the speaker
    bool buffered() const;
    // May the speaker take the next piece now? Without the live buffer option as soon as a burst is ready; with it after `prefill_frames` bursts are
    // queued (or the transmission went quiet or ended).
    bool playable(double now, int prefill_frames, double flush_seconds);
    void append(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
    void set_key(long long key);
    void finish() { finished = true; }
    void close();
    // The next 48 kHz piece for the speaker (SecretReplayCall.pop + render / take_pending): a waiting lost-burst piece, else the next burst decoded
    // with the key; empty when nothing is ready.
    std::string next_piece();

private:
    std::string bytes(const std::vector<std::int16_t>& pcm) const { return std::string(reinterpret_cast<const char*>(pcm.data()), pcm.size() * 2); }
    std::string render(const VoiceBurst& packet);

    double agc_gain_;
    long long written_ = 0, read_count_ = 0;
    std::deque<VoiceBurst> history_;          // the bursts not played yet
    std::deque<std::string> pending_out_;
    std::unique_ptr<AmbeCall> decoder_;
    Upsampler upsampler_;
};

}  // namespace audio
}  // namespace t98
