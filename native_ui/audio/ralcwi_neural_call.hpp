/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// One RALCWI call through the neural vocoder: ralcwi_ai/wave_decoder.py (WaveDecoder.feed / finish) in C++.
//
// feed(36 bytes or none, missed) -> 640 samples per packet (+ 640 per missed packet). The output is 240 samples (30 ms) behind
// the packet. A lost packet, a packet that fails the empirical parity check, and a gap each end the call's stream
// (its open 240 samples are played, the rest of the slot is silence); the next valid packet starts a fresh stream.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "json.hpp"
#include "ralcwi_front.hpp"
#include "ralcwi_layout.hpp"
#include "ralcwi_neural.hpp"

namespace t98::audio {

class RalcwiNeuralCall {
public:
    enum class Action : uint8_t { Concealed, ResearchVoice };
    struct Stats {
        int packets = 0, valid = 0, lost = 0, check_failed = 0;
        long long clipped_samples = 0;
    };

    // Both must outlive the call.
    RalcwiNeuralCall(const NeuralVocoder& vocoder, const RalcwiLayout& layout) : vocoder_(vocoder), layout_(layout) {}

    void reset();
    // payload: 36 bytes, or nullptr for one lost packet. missed: 0..25 packets lost before this one.
    // Throws std::invalid_argument for a missed count outside 0..25 and std::runtime_error for non-finite output.
    std::vector<short> feed(const uint8_t* payload, int missed = 0);
    // The call's held 240 samples (empty when no packet was fed since the last end); the call is closed afterwards.
    std::vector<short> finish();

    const std::vector<Action>& last_actions() const { return last_actions_; }
    const Stats& stats() const { return stats_; }

private:
    std::vector<short> pcm(const std::vector<float>& audio);
    std::vector<short> end_call();

    const NeuralVocoder& vocoder_;
    const RalcwiLayout& layout_;
    NeuralVocoder::Stream stream_;
    bool fresh_ = true;
    std::vector<Action> last_actions_;
    Stats stats_;
};

// core/audio/neural_ralcwi.py NeuralRalcwi.feed: the receiver's 1-2 bit correction (optionally soft), the call, and the silence gate.
// The first packet of a call ignores its gap (the playback inserts it itself); a gap is at most 25 packets.
class RalcwiLiveCall {
public:
    struct Options {
        const RalcwiCorrector* corrector = nullptr;   // null: no correction (ralcwi_fec off)
        bool soft_fec = false;                        // ralcwi_soft_fec: use the soft values when given
        bool gate = true;                             // ralcwi_silence_gate
    };
    RalcwiLiveCall(const NeuralVocoder& vocoder, const RalcwiLayout& layout, const Options& options)
        : call_(vocoder, layout), options_(options), gate_(layout) {}

    // payload: 36 bytes or nullptr (lost). soft: 288 values or nullptr. missed >= 0 (clamped to 25 after the first packet).
    std::vector<short> feed(const uint8_t* payload, int missed = 0, const float* soft = nullptr);
    // NeuralRalcwi.finish(): nothing is returned (the worker's held 240 samples are dropped with the session).
    std::vector<short> finish() { last_actions_.clear(); return {}; }

    const std::vector<RalcwiNeuralCall::Action>& last_actions() const { return last_actions_; }
    bool last_valid() const { return last_valid_; }
    int corrected() const { return corrected_; }
    int corrected_bits() const { return corrected_bits_; }
    const RalcwiNeuralCall::Stats& stats() const { return call_.stats(); }
    // NeuralRalcwi.metadata after the last feed: the worker's decoder metadata (WaveDecoder.metadata) with the receiver's counters added.
    nlohmann::ordered_json metadata() const;

private:
    RalcwiNeuralCall call_;
    Options options_;
    RalcwiSilenceGate gate_;
    std::vector<RalcwiNeuralCall::Action> last_actions_;
    int received_ = 0, corrected_ = 0, corrected_bits_ = 0, voiced_subframes_ = 0;
    bool last_valid_ = false;
};

}  // namespace t98::audio
