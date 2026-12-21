/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "call_audio.hpp"

#include <algorithm>

#include "audio_options.hpp"

extern "C" {
#include "listening_dsp.h"
}

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
const unsigned char kTables[] = {
#include "playback_tables.inc"
};

struct Phases {
    std::vector<double> flat;   // factor * taps, phase-major
    unsigned taps = 0;
    Phases() {
        const json t = json::parse(std::string(reinterpret_cast<const char*>(kTables), sizeof kTables));
        const auto& rows = t["interpolation6"];
        taps = static_cast<unsigned>(rows[0].size());
        for (const auto& row : rows) for (const auto& x : row) flat.push_back(x.get<double>());
    }
};

const Phases& phases() { static const Phases p; return p; }
}  // namespace

std::vector<std::int16_t> Upsampler::upsample(const std::int16_t* pcm, std::size_t count, bool hq) {
    if (!count) return {};
    std::vector<double> source(pcm, pcm + count);
    std::vector<std::int16_t> out(count * kUpsampleFactor);
    std::int32_t previous = previous_;
    const Phases& p = phases();
    if (hq) {
        if (!has_history_ || history_.size() != p.taps - 1) { history_.assign(p.taps - 1, static_cast<double>(previous_)); has_history_ = true; }
        std::vector<double> history = history_;
        if (listening_dsp_upsample(source.data(), count, kUpsampleFactor, p.flat.data(), p.taps, history.data(), &previous, out.data()) != 0) return {};
        history_ = history;
    } else {
        if (listening_dsp_upsample(source.data(), count, kUpsampleFactor, nullptr, 0, nullptr, &previous, out.data()) != 0) return {};
        has_history_ = false;
        history_.clear();
    }
    previous_ = previous;
    return out;
}

std::vector<std::vector<std::int16_t>> lost_frame_fill(AmbeCall& decoder, Upsampler& upsampler, const json& quality, const json& options, long long room) {
    const auto fill = options.find("fill_lost_frames");
    if (fill != options.end() && !audio_options::py_truthy(*fill)) return {};
    long long missed = 0;
    if (const auto it = quality.find("missed"); it != quality.end()) {
        if (it->is_boolean()) missed = it->get<bool>() ? 1 : 0;
        else if (const auto n = audio_options::py_int(*it)) missed = *n;
        else return {};   // int() of a list or object: TypeError, nothing is filled
    }
    missed = std::min<long long>(12, std::min(std::max(0LL, room), std::max(0LL, missed)));
    if (!missed) return {};
    const auto hq = options.find("hq_resampler");
    const auto pcm = upsampler.upsample(decoder.conceal_missing(missed, options), hq == options.end() ? true : audio_options::py_truthy(*hq));
    const std::size_t size = pcm.size() / static_cast<std::size_t>(missed);
    std::vector<std::vector<std::int16_t>> chunks;
    for (long long i = 0; i < missed; ++i) chunks.emplace_back(pcm.begin() + static_cast<std::ptrdiff_t>(i * size), pcm.begin() + static_cast<std::ptrdiff_t>((i + 1) * size));
    return chunks;
}

}  // namespace audio
}  // namespace t98
