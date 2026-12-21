/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// core/audio/listening_enhance.py ListenEnhancer on the C chain (listening_dsp_noise, listening_dsp_chain): the speaker-side noise reduction, low / high cut, clarity, compression,
// gain and limiter. Only what the speaker plays is changed. Replayed against the Python (tests/test_audio_listen_native.py).
#pragma once
#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace audio {

class ListenEnhancer {
public:
    explicit ListenEnhancer(unsigned rate = 48000);
    // apply the listening values of the audio settings (clamped like clean_value); rebuilds only what changed
    void configure(const nlohmann::ordered_json& values);
    bool active() const;
    void reset();
    // int16 mono bytes in, the same number of bytes out
    std::string process(const std::string& pcm);

private:
    struct Biquad { double b[3], a[3]; double state[2] = {0, 0}; };
    struct Noise {
        double alpha, floor;
        std::vector<double> history, tail, noise, power, gain;   // 1024, 128, 513 each
        bool initialized = false;
    };
    struct Compressor { double ratio, level, gain, attack, release; std::uint32_t block; };
    unsigned rate_;
    std::optional<std::array<int, 6>> settings_;
    double gain_ = 1.0;
    std::vector<Biquad> stages_;
    std::optional<Noise> noise_;
    std::optional<Compressor> compressor_;
    std::vector<double> window_, taper_, twiddles_;
};

}  // namespace audio
}  // namespace t98
