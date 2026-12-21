/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The live (non-replay) path of std_t98_multi_audio_service.AudioOutputWorker: the per-channel jitter buffers, which channels are ready to play, the simultaneous-playback
// limit, solo / mute / priority ducking and the mix of one 80 ms step, with the stored calls of sequential playback and the replays of secret calls (SecretReplayCall).
// The listening chain and the device are separate.
// Time is passed in, so a test can drive it. Replayed against the Python worker (tests/test_audio_mixer_native.py).
#pragma once
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "secret_replay.hpp"

namespace t98 {
namespace audio {

constexpr double kPriorityHoldSeconds = 1.5;
constexpr double kPlaybackCallEndSeconds = 1.5;
constexpr double kLiveFlushSeconds = 0.25;
constexpr long long kBurstBytes = 7680;          // 80 ms of 48 kHz 16 bit mono
constexpr long long kQueueHeadroomFrames = 6;
constexpr long long kQueueMaxBytes = 76800;      // 0.8 s

struct EnqueueStats { long long pending_bytes = 0, total_pending_bytes = 0, dropped_bytes = 0, dropped_chunks = 0; };

struct Rendered {
    std::string pcm;                  // 48 kHz int16 mono bytes (after the optional listening chain)
    std::set<int> channels;           // the channels that are audible in it
    bool denoised = false;            // it went through the listening chain (the caller resets the chain when the speaker then goes idle)
};

class LiveMixer {
public:
    // settings, refreshed from the audio settings by the service
    std::set<int> solo, mute, priority;
    double duck_gain = 0.25, gain = 1.0;
    int prefill_frames = 4;
    long long max_playback = 0;
    // "simultaneous" (live jitter buffers) or "sequential": every call is stored and played one after another, in the order they began
    std::string playback_mode = "simultaneous";
    std::string sequential_error;
    void set_playback_mode(const std::string& mode, double now);
    // the call of this channel ends (a new decoder opens): its stored audio plays out and the next burst starts another call
    void finish_channel(int channel);
    // AudioOutputWorker.enqueue_secret: the call plays its stored bursts (decoded with its key) when it is ready; it may be enqueued again at any time
    void enqueue_secret(const std::shared_ptr<SecretReplayCall>& call);
    // the chain after the mix (the listening enhancer / AI denoise); identity by default
    std::function<std::string(const std::string&)> denoise;
    // a channel's jitter buffer ran empty (health log: AudioHealthLog.ran_dry)
    std::function<void(int channel, double now)> on_ran_dry;
    // the channel has audio queued ahead of the speaker (AudioOutputWorker.note_arrival's in_buffer)
    bool in_buffer(int channel, const std::set<int>& prepared = {}, const std::set<int>& writing = {}) const;

    // nothing to queue for an empty burst
    std::optional<EnqueueStats> enqueue(int channel, const std::string& pcm, bool preview, double now);
    // one render step: a mixed 80 ms piece of the channels that are ready (nothing when none is). `prepared` / `writing`: channels whose audio is already ahead of the device
    std::optional<Rendered> render(double now, const std::set<int>& prepared = {}, const std::set<int>& writing = {});
    // bursts to insert so that, with the burst about to be queued, the channel is back at its jitter-buffer target (AudioOutputWorker.fill_room)
    long long fill_room(int channel, const std::set<int>& prepared = {}, const std::set<int>& writing = {});
    long long pending_bytes() const;
    bool has_pending() const;
    std::size_t queue_trim_events() const { return trim_events_; }

    // the steps of render, public for the tests
    std::set<int> ready_channels(double now, const std::set<int>& prepared, const std::set<int>& writing);
    struct Popped { std::vector<std::pair<int, std::string>> chunks; std::set<int> audible; };
    Popped pop(const std::set<int>& ready, double now = 0);
    std::map<int, double> weights(const std::vector<int>& channels, const std::set<int>& audible, double now);
    std::pair<std::string, bool> speaker_chunk(const std::vector<std::pair<int, std::string>>& chunks, const std::map<int, double>& weights);

private:
    struct ChannelQueue { std::deque<std::string> chunks; long long pending_bytes = 0; bool primed = false; double last_enqueue_at = 0, first_enqueue_at = 0; };
    void apply_playback_limit(const std::vector<int>& candidates, std::map<int, double>& weights, double now);
    std::string mix(const std::vector<std::string>& chunks, double gain, const std::vector<double>& weights) const;
    std::vector<std::pair<int, ChannelQueue>> channels_;   // in the order they started (as the Python dict)
    ChannelQueue* find(int channel);
    struct StoredCall {   // core/audio/pcm_replay.PcmReplayCall, or (secret set) a SecretReplayCall's place in the speaker's schedule
        int channel = 0;
        bool finished = false, primed = false;
        double last_append_at = 0;
        long long pending_bytes = 0, order = 0;
        std::deque<std::string> chunks;
        std::shared_ptr<SecretReplayCall> secret;
        bool is_secret() const { return secret != nullptr; }
        bool is_finished() const { return secret ? secret->finished : finished; }
        bool is_closed() const { return secret && secret->closed; }
        long long queued() const { return secret ? secret->queued() : (pending_bytes + kBurstBytes - 1) / kBurstBytes; }
        bool ready() const { return secret ? secret->ready() : pending_bytes > 0; }
        bool has_output() const { return secret ? secret->has_output() : pending_bytes > 0; }
        bool playable(double now, int prefill, double flush) {
            if (secret) return secret->playable(now, prefill, flush);
            if (!ready()) return false;
            primed = primed || queued() >= prefill || finished || now - last_append_at >= flush;
            return primed;
        }
        // the call is over: closed, or finished with nothing (or nothing that can still be played) left (_prune_replays_locked)
        bool expired() const {
            if (secret) return secret->closed || (secret->finished && !secret->has_output() && (!secret->queued() || (!secret->key && !secret->pending_search)));
            return finished && !ready();
        }
    };
    using CallPtr = std::shared_ptr<StoredCall>;
    std::optional<EnqueueStats> enqueue_stored(int channel, const std::string& pcm, double now);
    void prune(double now);
    std::vector<CallPtr> selected(double now);
    long long stored_bytes() const;
    std::vector<std::pair<int, std::vector<CallPtr>>> calls_;   // by channel, in the order the channels first had a call
    std::map<int, CallPtr> current_;
    CallPtr active_;
    long long call_order_ = 0;
    std::set<int> preview_channels_;
    std::vector<std::pair<int, double>> admitted_, refused_;
    double priority_active_until_ = 0;
    std::size_t trim_events_ = 0;
};

}  // namespace audio
}  // namespace t98
