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
// core/audio/listening_agc.ListeningAgc in C++ (the recording tool's "録音途中の音量に緩やかに追従"): one recording's gain state across its render chunks,
// running the shared C core listening_dsp_agc.
#pragma once
#include <cstdint>
#include <vector>

namespace t98 {
namespace keytool {

class ListeningFollower {
public:
    explicit ListeningFollower(unsigned rate = 48000);
    // chunks end on a 20 ms boundary (the last one may be shorter)
    std::vector<std::int16_t> process(const std::int16_t* pcm, std::size_t count);
private:
    unsigned rate_, frame_;
    double state_[11];
    std::vector<double> curves_;   // exp(-t / tau) for the taus .08, .18, .30, .001
};

}  // namespace keytool
}  // namespace t98
