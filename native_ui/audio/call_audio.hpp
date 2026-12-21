/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// What the service does with a decoded call's PCM before it is queued: the 8 kHz -> 48 kHz interpolation of VoicePlayback.upsample (the C kernel
// listening_dsp_upsample with the polyphase filter of the tables) and the lost-burst fill of std_t98_multi_audio_service._lost_frame_fill.
#pragma once
#include <cstdint>
#include <vector>

#include "ambe_call.hpp"

namespace t98 {
namespace audio {

constexpr int kUpsampleFactor = 6;

class Upsampler {
public:
    // `hq`: the polyphase FIR interpolator (history kept across calls), else linear interpolation. Empty input gives empty output.
    std::vector<std::int16_t> upsample(const std::int16_t* pcm, std::size_t count, bool hq);
    std::vector<std::int16_t> upsample(const std::vector<std::int16_t>& pcm, bool hq) { return upsample(pcm.data(), pcm.size(), hq); }
    int previous_sample() const { return previous_; }

private:
    std::int32_t previous_ = 0;
    std::vector<double> history_;
    bool has_history_ = false;
};

// 48 kHz chunks (one per lost 80 ms burst) to play before this burst; `room` is how many bursts the channel's jitter buffer is below its target
std::vector<std::vector<std::int16_t>> lost_frame_fill(AmbeCall& decoder, Upsampler& upsampler, const nlohmann::ordered_json& quality, const nlohmann::ordered_json& options, long long room = 12);

}  // namespace audio
}  // namespace t98
