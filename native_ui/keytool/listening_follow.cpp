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
#include "listening_follow.hpp"

#include <algorithm>
#include <cmath>

#define LISTENING_DSP_EXPORTS   // the kernels are compiled into the playback core (static), not imported from listening_dsp.dll
extern "C" {
#include "listening_dsp.h"
}

namespace t98 {
namespace keytool {

ListeningFollower::ListeningFollower(unsigned rate) : rate_(rate), frame_(static_cast<unsigned>(std::max(1.0, std::round(rate * 0.02)))) {
    // target_rms, peak_limit, gain, started, silence_floor, relative_floor, level_power, speech_seconds, weak_tau, max_gain, min_gain
    const double init[11] = {4000.0, 30000.0, 1.0, 0.0, 25.0, std::pow(10.0, -18.0 / 20.0), 0.0, 0.0, 1.5, 32.0, 0.125};
    for (int i = 0; i < 11; ++i) state_[i] = init[i];
    for (const double tau : {0.08, 0.18, 0.30, 0.001})
        for (unsigned n = 0; n < frame_; ++n) curves_.push_back(std::exp(-(static_cast<double>(n) / rate_) / tau));
}

std::vector<std::int16_t> ListeningFollower::process(const std::int16_t* pcm, std::size_t count) {
    std::vector<std::int16_t> out(count);
    if (count && listening_dsp_agc(state_, rate_, frame_, curves_.data(), pcm, count, out.data()) != 0) return std::vector<std::int16_t>(pcm, pcm + count);
    return out;
}

}  // namespace keytool
}  // namespace t98
