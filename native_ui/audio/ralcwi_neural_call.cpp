/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ralcwi_neural_call.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

namespace t98::audio {

void RalcwiNeuralCall::reset() {
    stream_.reset();
    fresh_ = true;
    last_actions_.clear();
    stats_ = Stats{};
}

std::vector<short> RalcwiNeuralCall::pcm(const std::vector<float>& audio) {
    std::vector<short> out(audio.size());
    for (size_t i = 0; i < audio.size(); ++i) {
        if (!std::isfinite(audio[i])) throw std::runtime_error("non-finite neural output");
        if (std::fabs(audio[i]) >= 1.f) ++stats_.clipped_samples;
        out[i] = NeuralVocoder::to_pcm(audio[i]);
    }
    return out;
}

// The current call's last 240 samples (its open frames), then a fresh state.
std::vector<short> RalcwiNeuralCall::end_call() {
    std::vector<short> tail;
    if (stream_.started) tail = pcm(vocoder_.finish(stream_));
    else stream_.reset();
    fresh_ = true;
    return tail;
}

std::vector<short> RalcwiNeuralCall::feed(const uint8_t* payload, int missed) {
    if (missed < 0 || missed > 25) throw std::invalid_argument("missed must be an integer from 0 through 25");
    const bool present = payload != nullptr;
    const bool valid = present && layout_.check_ok(payload);
    last_actions_.assign(static_cast<size_t>(missed) * 4, Action::Concealed);
    ++stats_.packets;
    std::vector<short> out;
    const auto silent_slot = [&](size_t samples) {
        std::vector<short> tail = end_call();
        out.insert(out.end(), tail.begin(), tail.end());
        out.insert(out.end(), samples - tail.size(), 0);
    };
    if (missed) {
        stats_.lost += missed;
        silent_slot(static_cast<size_t>(missed) * NeuralVocoder::kPacketSamples);
    }
    if (!valid) {
        ++(present ? stats_.check_failed : stats_.lost);
        last_actions_.insert(last_actions_.end(), 4, Action::Concealed);
        silent_slot(NeuralVocoder::kPacketSamples);
    } else {
        ++stats_.valid;
        std::vector<float> inputs(static_cast<size_t>(RalcwiLayout::kSubframes) * RalcwiLayout::kInputSize);
        layout_.inputs(payload, inputs.data());
        std::vector<short> block = pcm(vocoder_.feed(stream_, inputs.data()));
        if (fresh_) {   // before the call's first frame window (as the offline output)
            for (int i = 0; i < NeuralVocoder::kStreamDelay; ++i) block[i] = 0;
            fresh_ = false;
        }
        out.insert(out.end(), block.begin(), block.end());
        last_actions_.insert(last_actions_.end(), 4, Action::ResearchVoice);
    }
    return out;
}

std::vector<short> RalcwiNeuralCall::finish() {
    last_actions_.clear();
    return end_call();
}

std::vector<short> RalcwiLiveCall::feed(const uint8_t* payload, int missed, const float* soft) {
    if (missed < 0) throw std::invalid_argument("missed must not be negative");
    const int gap = received_ ? std::min(missed, 25) : 0;
    std::array<uint8_t, RalcwiLayout::kPayloadBytes> corrected{};
    if (payload) {
        std::copy(payload, payload + RalcwiLayout::kPayloadBytes, corrected.begin());
        if (options_.corrector) {
            const auto result = options_.soft_fec && soft ? options_.corrector->correct_soft(payload, soft)
                                                          : options_.corrector->correct(payload);
            corrected = result.payload;
            corrected_ += result.bits > 0;
            corrected_bits_ += result.bits;
        }
        payload = corrected.data();
    }
    std::vector<short> pcm = call_.feed(payload, gap);
    ++received_;
    last_actions_ = call_.last_actions();
    const auto& actions = last_actions_;
    voiced_subframes_ += static_cast<int>(std::count(actions.begin(), actions.end(), RalcwiNeuralCall::Action::ResearchVoice));
    last_valid_ = true;
    for (size_t i = actions.size() >= 4 ? actions.size() - 4 : 0; i < actions.size(); ++i)
        if (actions[i] == RalcwiNeuralCall::Action::Concealed) last_valid_ = false;
    if (options_.gate) pcm = gate_.apply(pcm, last_valid_ ? payload : nullptr);
    return pcm;
}

nlohmann::ordered_json RalcwiLiveCall::metadata() const {
    using json = nlohmann::ordered_json;
    const auto& s = call_.stats();
    json actions = json::array();
    for (auto a : call_.last_actions()) actions.push_back(a == RalcwiNeuralCall::Action::ResearchVoice ? "RESEARCH_VOICE" : "CONCEALED");
    json m = json::object();   // the keys and their order of WaveDecoder.metadata, then neural_ralcwi.NeuralRalcwi.metadata's additions
    m["codec"] = "ralcwi";
    m["backend"] = "neural-wave-cpu";
    m["label"] = "ニューラルボコーダv6 (RALCWI AI)";   // WaveDecoder's own label is replaced by NeuralRalcwi's, at the same position
    m["compatible_speech_decoder"] = false;
    m["hardware_evaluation"] = "unverified";
    m["packet_ms"] = 80;
    m["added_packet_lookahead_ms"] = 0;
    m["algorithmic_delay_ms"] = NeuralVocoder::kStreamDelay / 8.0;
    m["pcm_rate"] = 8000;
    m["pcm_actions"] = actions;
    m["packets"] = s.packets;
    m["valid"] = s.valid;
    m["lost"] = s.lost;
    m["check_failed"] = s.check_failed;
    m["clipped_samples"] = s.clipped_samples;
    m["concealed"] = s.lost + s.check_failed;
    m["voiced_subframes"] = voiced_subframes_;
    m["corrected"] = corrected_;
    m["corrected_bits"] = corrected_bits_;
    m["receiver_fec"] = options_.corrector != nullptr;
    return m;
}

}  // namespace t98::audio
