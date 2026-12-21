/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// VoicePlayback's SpeechAgc (core/audio/voice_playback.py) on the C kernel listening_dsp_speech, and listening_enhance.agc_params.
#pragma once
#include <cstdint>
#include <optional>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace audio {

struct SpeechAgcParams { double target = .12, max_gain = 11.2, floor = .01, release = .8; };

// nullopt while none of agc_target_db / agc_max_boost_db / agc_floor_db / agc_speed was ever set (the built-in values).
std::optional<SpeechAgcParams> agc_params(const nlohmann::ordered_json& options);

class SpeechAgc {
public:
    explicit SpeechAgc(double gain = 1.0) : gain_(gain) { new_segment(); }
    void new_segment() { env_ = 0; fast_left_ = 4000; }
    // Throws std::runtime_error when the kernel refuses the input.
    std::vector<std::int16_t> process(const std::vector<std::int16_t>& pcm, const std::optional<SpeechAgcParams>& params);
    double gain() const { return gain_; }

private:
    double gain_, env_ = 0, fast_left_ = 4000;
};

}  // namespace audio
}  // namespace t98
