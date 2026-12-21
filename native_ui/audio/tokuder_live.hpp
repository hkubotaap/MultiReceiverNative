/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
 * Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
 *   connection of the model to the receiver (live playback).
 * Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// The live TOKUDER (STD-T99) voice of the audio service: core/audio/tokuder_live.py (Decoder, LiveTokuder) on the C parts t99_core.c (the frame,
// the call's identity, the TCH code) and tokuder_core.c (the neural decoder, weights from app/tools/export_tokuder_weights.py).
//
// A voice packet carries its dewhitened frame (frame_dw_hex); its four TCH slots become 48 voice bits each, which a decoder thread turns into
// 8 kHz speech (the audio loop never waits for it); the speech is collected on the channel's next packet or idle tick. Lost RF frames and FACCH
// halves are erased slots repeating the previous frame's bits. A control-only frame or 0.3 s without frames ends the interval.
#pragma once
#include <array>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "call_audio.hpp"
#include "json.hpp"
#include "voice_packets.hpp"

extern "C" {
#include "t99_core.h"
#include "tokuder_core.h"
}

namespace t98 {
namespace audio {

// tokuder_live.Decoder with the C worker (NativeWorker): submit() never blocks, results are taken per channel.
class TokuderDecoder {
public:
    struct Event {
        std::mutex mutex;
        std::condition_variable wake;
        bool set = false;
        void signal();
        void wait(double seconds);
    };
    // weights: the .tkw file (empty: not found, the decoder reports it)
    explicit TokuderDecoder(std::string weights);
    ~TokuderDecoder();
    // rows: n * 48 bits. With `final` the call's remaining samples are flushed and the returned event is set when the job is done.
    std::shared_ptr<Event> submit(int channel, long long call, std::vector<std::uint8_t> rows, bool final = false);
    void drop(long long call);
    void start();                                   // the thread (loads the model on its first job)
    void prepare();                                 // make the thread load the model before the first call
    std::vector<std::int16_t> take(int channel);
    std::vector<int> channels_ready();
    std::string error() const;
    bool starting() const { return starting_; }

private:
    struct Job { enum Kind { Push, Drop, Prepare, Quit } kind; int channel; long long call; std::vector<std::uint8_t> rows; bool final; };
    void run();
    bool ensure_worker();
    std::vector<std::int16_t> push(long long call, const std::vector<std::uint8_t>& rows, bool final);
    void forget_stream(long long call);
    void close_worker();

    std::string weights_;
    mutable std::mutex mutex_;
    std::condition_variable jobs_wake_;
    std::deque<Job> jobs_;
    std::map<int, std::vector<std::vector<std::int16_t>>> ready_;
    std::map<long long, std::shared_ptr<Event>> finished_;
    std::string error_;
    std::atomic<bool> starting_{false};
    double failed_at_ = -1;
    std::thread thread_;
    TkModel* model_ = nullptr;
    std::map<long long, TkStream*> streams_;
};

class LiveTokuder {
public:
    struct Fed { std::vector<std::int16_t> pcm; std::string status; };
    // weights: as TokuderDecoder; the folder the default comes from is `repo_root`/vocoders/tokuder (TOKUDER_WEIGHTS overrides)
    explicit LiveTokuder(const std::string& repo_root);
    // one voice packet of a TOKUDER channel -> the speech ready now, and the status text
    Fed feed(const VoiceBurst& packet, double now);
    nlohmann::ordered_json call_quality(int channel) const;       // {"t99": {...}} or {}
    // (channel, pcm) decoded since the last packet; intervals without frames are flushed
    std::vector<std::pair<int, std::vector<std::int16_t>>> idle(double now);
    std::vector<std::int16_t> upsample(int channel, const std::vector<std::int16_t>& pcm, bool hq);
    void prepare() { decoder_.prepare(); }
    void forget(int channel);
    void forget_all();

private:
    struct CallDeleter { void operator()(T99Call* call) const { t99_call_free(call); } };
    struct Channel {
        std::unique_ptr<T99Call, CallDeleter> info{t99_call_new()};
        std::optional<long long> call;
        double last_seen = 0;
        std::array<std::uint8_t, 48> previous{};
        std::unique_ptr<Upsampler> converter;
        long long frames = 0, erased = 0;
    };
    void open(Channel& state);
    void close(int channel, Channel& state, bool wait = false);
    void push(int channel, Channel& state, const std::array<const std::uint8_t*, 4>& slots);
    std::string status(int channel, const std::string& extra = "") const;
    static std::string weights_path(const std::string& repo_root);

    TokuderDecoder decoder_;
    std::map<int, Channel> channels_;
};

}  // namespace audio
}  // namespace t98
