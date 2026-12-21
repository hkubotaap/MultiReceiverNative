/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ralcwi_front.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <set>

namespace t98::audio {

namespace {
int bit_of(const uint8_t* payload, int index) { return (payload[index >> 3] >> (7 - (index & 7))) & 1; }
constexpr int kLevelMasks[4] = {0, 0, 0, 28};
constexpr int kSilentFrom = 30;
}  // namespace

RalcwiCorrector::RalcwiCorrector(const RalcwiLayout& layout) : layout_(layout) {
    const auto& matrix = layout.matrix();
    const int rows = static_cast<int>(matrix.size());
    column_key_.assign(RalcwiLayout::kPayloadBits, Key{});
    for (int c = 0; c < RalcwiLayout::kPayloadBits; ++c) {
        Key key;
        for (int r = 0; r < rows; ++r) {
            if (!((matrix[r][c >> 6] >> (c & 63)) & 1)) continue;
            if (r < 64) key.hi |= uint64_t{1} << (63 - r); else key.lo |= uint64_t{1} << (95 - r);
        }
        column_key_[c] = key;
        if (key) covered_.push_back(c);
    }
    // Every 1- and 2-bit pattern, in the Python order; a syndrome seen more than once is dropped, the zero syndrome too.
    std::unordered_map<Key, std::pair<int, std::array<int16_t, 2>>, KeyHash> seen;
    const auto add = [&](const Key& key, int16_t a, int16_t b) {
        auto it = seen.find(key);
        if (it == seen.end()) seen.emplace(key, std::make_pair(1, std::array<int16_t, 2>{a, b})); else ++it->second.first;
    };
    for (size_t i = 0; i < covered_.size(); ++i) add(column_key_[covered_[i]], static_cast<int16_t>(covered_[i]), -1);
    for (size_t i = 0; i < covered_.size(); ++i)
        for (size_t j = i + 1; j < covered_.size(); ++j)
            add(column_key_[covered_[i]] ^ column_key_[covered_[j]], static_cast<int16_t>(covered_[i]), static_cast<int16_t>(covered_[j]));
    for (const auto& [key, entry] : seen)
        if (entry.first == 1 && key) table_.emplace(key, entry.second);
}

RalcwiCorrector::Key RalcwiCorrector::syndrome(const uint8_t* payload) const {
    uint64_t bits[5] = {0, 0, 0, 0, 0};
    for (int c = 0; c < RalcwiLayout::kPayloadBits; ++c)
        if (bit_of(payload, c)) bits[c >> 6] |= uint64_t{1} << (c & 63);
    Key key;
    const auto& matrix = layout_.matrix();
    for (size_t r = 0; r < matrix.size(); ++r) {
        int parity = layout_.parity()[r];
        for (int w = 0; w < 5; ++w) parity ^= static_cast<int>(__popcnt64(matrix[r][w] & bits[w]) & 1);
        if (!parity) continue;
        if (r < 64) key.hi |= uint64_t{1} << (63 - r); else key.lo |= uint64_t{1} << (95 - r);
    }
    return key;
}

RalcwiCorrector::Result RalcwiCorrector::correct(const uint8_t* payload) const {
    Result result{{}, 0};
    std::copy(payload, payload + RalcwiLayout::kPayloadBytes, result.payload.begin());
    const Key key = syndrome(payload);
    if (!key) return result;
    const auto it = table_.find(key);
    if (it == table_.end()) return result;
    for (int16_t position : it->second) {
        if (position < 0) continue;
        result.payload[position >> 3] ^= static_cast<uint8_t>(0x80 >> (position & 7));
        ++result.bits;
    }
    return result;
}

RalcwiCorrector::Result RalcwiCorrector::correct_soft(const uint8_t* payload, const float* soft, int flips) const {
    if (!soft) return correct(payload);
    Result result{{}, 0};
    std::copy(payload, payload + RalcwiLayout::kPayloadBytes, result.payload.begin());
    const Key start = syndrome(payload);
    if (!start) return result;
    // A soft value that contradicts the hard bit is no evidence for that bit.
    std::array<double, RalcwiLayout::kPayloadBits> reliability{};
    for (int c = 0; c < RalcwiLayout::kPayloadBits; ++c) {
        const double value = soft[c];
        reliability[c] = ((value < 0) == (bit_of(payload, c) == 1)) ? std::fabs(value) : 0.0;
    }
    std::vector<int> order(covered_);
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return reliability[a] < reliability[b]; });
    order.resize(std::min<size_t>(static_cast<size_t>(flips), order.size()));
    double best_cost = 0;
    std::set<int> best;
    bool have = false;
    for (unsigned mask = 0; mask < (1u << order.size()); ++mask) {
        Key key = start;
        std::set<int> flipped;
        for (size_t i = 0; i < order.size(); ++i)
            if (mask >> i & 1) { key = key ^ column_key_[order[i]]; flipped.insert(order[i]); }
        if (key) {
            const auto it = table_.find(key);
            if (it == table_.end()) continue;
            for (int16_t position : it->second) {
                if (position < 0) continue;
                if (!flipped.erase(position)) flipped.insert(position);   // symmetric difference
            }
        }
        double cost = 0;
        for (int position : flipped) cost += reliability[position];
        if (!flipped.empty() && (!have || cost < best_cost)) { have = true; best_cost = cost; best = flipped; }
    }
    if (!have) return result;
    for (int position : best) result.payload[position >> 3] ^= static_cast<uint8_t>(0x80 >> (position & 7));
    result.bits = static_cast<int>(best.size());
    return result;
}

RalcwiSilenceGate::RalcwiSilenceGate(const RalcwiLayout& layout) {
    for (int s = 0; s < 4; ++s)
        for (int b = 0; b < 5; ++b) positions_[s][b] = layout.level_bit_position(s, b);
}

std::array<bool, 4> RalcwiSilenceGate::silent_slots(const uint8_t* payload) const {
    std::array<bool, 4> out{};
    for (int s = 0; s < 4; ++s) {
        int level = 0;
        for (int b = 0; b < 5; ++b) level |= bit_of(payload, positions_[s][b]) << b;
        out[s] = (level ^ kLevelMasks[s]) >= kSilentFrom;
    }
    return out;
}

std::vector<short> RalcwiSilenceGate::apply(const std::vector<short>& pcm, const uint8_t* payload) {
    if (pcm.size() != static_cast<size_t>(4 * kSlot)) { reset(); return pcm; }
    std::array<bool, 4> silent{};
    if (!payload && previous_silent_) silent.fill(true);
    else if (!payload) { reset(); return pcm; }
    else silent = silent_slots(payload);
    std::vector<short> out(pcm.size());
    for (int s = 0; s < 4; ++s) {
        const bool mute = silent[s] && previous_silent_;
        const double target = mute ? 0.0 : 1.0, start = last_;
        for (int i = 0; i < kSlot; ++i) {
            double gain = target;
            if (start != target && i < kFade) gain = static_cast<double>(i + 1) * ((target - start) / (kFade + 1)) + start;   // np.linspace(start, target, fade+2)[1:-1]
            out[s * kSlot + i] = static_cast<short>(std::nearbyint(pcm[s * kSlot + i] * gain));
        }
        last_ = target;
        previous_silent_ = silent[s];
    }
    return out;
}

}  // namespace t98::audio
