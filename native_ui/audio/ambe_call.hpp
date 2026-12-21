/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// One AMBE+2 call decoded in C (the C++ twin of core/audio/native_playback.py NativePlayback): the playback core t98pb_* with the codec, the tables and the
// options bound the way core.audio.native_playback._bound / option_values / _reference_packet_values bind them. Replayed against the Python
// (tests/test_audio_playback_native.py).
#pragma once
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"
#include "voice_packets.hpp"

extern "C" {
#include "playback_core.h"
}

namespace t98 {
namespace audio {

// option_values(options): nullopt when the stream needs another engine (here: never; the playback engine setting is not used)
std::optional<T98PlaybackOptions> playback_options(const nlohmann::ordered_json& options);

struct DecodedBurst {
    std::vector<std::int16_t> pcm;                      // 640 samples at 8 kHz? (four 20 ms blocks: 160 each)
    std::optional<std::vector<std::string>> payloads;   // the four 2450-bit payloads (7 bytes each) when the C core produced them
};

class AmbeCall {
public:
    explicit AmbeCall(double agc_gain = 1.0);
    ~AmbeCall();
    AmbeCall(const AmbeCall&) = delete;
    AmbeCall& operator=(const AmbeCall&) = delete;
    // false (nothing decoded) when the packet is not one the C core takes: another codec, a payload that is not one RAW 3600 burst, odd metadata
    bool takes(const VoiceBurst& packet) const;
    bool decode(const VoiceBurst& packet, long long key, const nlohmann::ordered_json& options, DecodedBurst& out, std::string* error);
    // the secret key search's view of a RAW 3600 burst: its four 2450 payloads joined (28 bytes) and whether all four blocks passed the hard FEC
    bool fec(const VoiceBurst& packet, std::string& payloads_2450, bool& good) const;
    std::vector<std::int16_t> conceal_missing(long long frames, const nlohmann::ordered_json& options);
    std::optional<bool> secret() const;
    void set_secret(std::optional<bool> value);
    std::string last_reason() const;
    std::vector<std::string> recording_actions() const;
    void agc(double& gain, double& env, double& fast_left) const;
    void new_segment();
    void close_codec();

private:
    T98Playback* core_ = nullptr;
};

}  // namespace audio
}  // namespace t98
