/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "speech_agc.hpp"

#include <cmath>
#include <stdexcept>
#include <string>

#include "audio_options.hpp"
#include "listening_dsp.h"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

std::optional<SpeechAgcParams> agc_params(const json& options) {
    static const char* const keys[] = {"agc_target_db", "agc_max_boost_db", "agc_floor_db", "agc_speed"};
    bool any = false;
    for (const char* key : keys) any = any || options.contains(key);
    if (!any) return std::nullopt;
    const auto level = [&](const char* name, double fallback) {
        const auto it = options.find(name);
        if (it == options.end() || it->is_null()) return fallback;
        return std::pow(10.0, static_cast<double>(audio_options::field_value(json{{name, *it}}, name).get<long long>()) / 20.0);
    };
    SpeechAgcParams p;
    p.target = level("agc_target_db", .12);
    p.max_gain = level("agc_max_boost_db", 11.2);
    p.floor = level("agc_floor_db", .01);
    const auto speed = options.find("agc_speed");
    const std::string name = speed == options.end() ? "normal" : audio_options::clean_speed(*speed);
    p.release = name == "slow" ? 1.6 : name == "fast" ? .4 : .8;
    return p;
}

std::vector<std::int16_t> SpeechAgc::process(const std::vector<std::int16_t>& pcm, const std::optional<SpeechAgcParams>& params) {
    if (pcm.empty()) return {};
    const SpeechAgcParams p = params.value_or(SpeechAgcParams{});
    double coefficients[7] = {p.target, p.max_gain, p.floor, 0, 0, 0, 0};
    const double seconds[4] = {.05, .02, p.release, .1};
    for (int i = 0; i < 4; ++i) coefficients[3 + i] = 1 - std::exp(-1 / (seconds[i] * 8000));
    for (double v : coefficients) if (!std::isfinite(v)) throw std::runtime_error("invalid speech AGC parameters");
    double state[3] = {gain_, env_, fast_left_};
    std::vector<std::int16_t> out(pcm.size());
    if (listening_dsp_speech(state, coefficients, pcm.data(), pcm.size(), nullptr, 0, out.data())) throw std::runtime_error("invalid native speech AGC input");
    gain_ = state[0]; env_ = state[1]; fast_left_ = std::floor(state[2]);
    return out;
}

}  // namespace audio
}  // namespace t98
