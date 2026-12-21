/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// What the receiver does to RALCWI packets around the neural vocoder (core/audio/independent_ralcwi.py _Table.correct /
// correct_soft, core/audio/ralcwi_silence_gate.py SilenceGate), from the layout's check matrix and level positions.
#pragma once

#include <array>
#include <cstdint>
#include <unordered_map>
#include <vector>

#include "ralcwi_layout.hpp"

namespace t98::audio {

// 1- and 2-bit error correction with the 96 packet checks (every such pattern has its own syndrome), and the soft-decision
// (Chase) variant. Built once from a layout; immutable and shareable.
class RalcwiCorrector {
public:
    static constexpr int kSoftFlips = 8;       // the least reliable checked bits whose flips are tried

    explicit RalcwiCorrector(const RalcwiLayout& layout);

    struct Result { std::array<uint8_t, RalcwiLayout::kPayloadBytes> payload; int bits; };
    // The payload itself (bits 0) when it passes or cannot be repaired.
    Result correct(const uint8_t* payload) const;
    // soft: 288 values, positive = bit 0, magnitude = reliability (frame_layout). Falls back to correct() when null.
    Result correct_soft(const uint8_t* payload, const float* soft, int flips = kSoftFlips) const;

private:
    struct Key {
        uint64_t hi = 0, lo = 0;
        bool operator==(const Key& o) const { return hi == o.hi && lo == o.lo; }
        Key operator^(const Key& o) const { return {hi ^ o.hi, lo ^ o.lo}; }
        explicit operator bool() const { return hi || lo; }
    };
    struct KeyHash { size_t operator()(const Key& k) const { return static_cast<size_t>(k.hi * 0x9e3779b97f4a7c15ull ^ (k.lo + 0x7f4a7c15ull)); } };
    Key syndrome(const uint8_t* payload) const;

    const RalcwiLayout& layout_;
    std::vector<int> covered_;                 // columns used by at least one check, ascending
    std::vector<Key> column_key_;              // per payload bit (288)
    std::unordered_map<Key, std::array<int16_t, 2>, KeyHash> table_;   // unique syndromes -> bit positions (second -1 for one bit)
};

// Idle and silent slots stay silent: a slot is silent when its level (slot 3's XOR 28 removed) is 30 or 31; it is muted when
// the slot before it in time was silent too, with a 5 ms fade. payload nullptr = a lost or check-failed packet.
class RalcwiSilenceGate {
public:
    static constexpr int kSlot = 160, kFade = 40;
    explicit RalcwiSilenceGate(const RalcwiLayout& layout);
    void reset() { previous_silent_ = false; last_ = 1.0; }
    // pcm: 640 samples (anything else passes unchanged and resets). Returns the gated copy.
    std::vector<short> apply(const std::vector<short>& pcm, const uint8_t* payload);

private:
    std::array<bool, 4> silent_slots(const uint8_t* payload) const;
    std::array<std::array<int, 5>, 4> positions_{};
    bool previous_silent_ = false;
    double last_ = 1.0;
};

}  // namespace t98::audio
