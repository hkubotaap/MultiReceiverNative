/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ralcwi_layout.hpp"

#include <intrin.h>

#include <fstream>
#include <set>
#include <stdexcept>

#include "json.hpp"

namespace t98::audio {

namespace {
int bit_of(const uint8_t* payload, int index) { return (payload[index >> 3] >> (7 - (index & 7))) & 1; }

[[noreturn]] void invalid(const char* what) { throw std::runtime_error(std::string("invalid RALCWI layout: ") + what); }
}  // namespace

RalcwiLayout RalcwiLayout::load(const std::wstring& json_path) {
    std::ifstream in(json_path, std::ios::binary);
    if (!in) throw std::runtime_error("RALCWI layout file could not be opened");
    const auto data = nlohmann::json::parse(in);
    if (data.value("kind", "") != "ralcwi_empirical_layout_v1") invalid("kind");
    RalcwiLayout layout;
    const auto& positions = data.at("positions");
    if (positions.size() != kSubframes) invalid("positions");
    std::set<int> seen;
    for (int s = 0; s < kSubframes; ++s) {
        if (positions[s].size() != 27) invalid("positions");
        for (int i = 0; i < 27; ++i) {
            const int value = positions[s][i].get<int>();
            if (value < 0 || value >= kPayloadBits) invalid("positions");
            layout.positions_[s][i] = value;
            seen.insert(value);
        }
    }
    if (seen.size() != 108) invalid("overlapping subframe positions");
    for (const char* name : {"pitch_weights", "level_weights"}) {
        const auto& weights = data.at(name);
        if (weights.size() != 5) invalid(name);
        std::set<int> set;
        for (int i = 0; i < 5; ++i) {
            const int w = weights[i].get<int>();
            (name[0] == 'p' ? layout.pitch_weights_ : layout.level_weights_)[i] = w;
            set.insert(w);
        }
        if (set != std::set<int>{1, 2, 4, 8, 16}) invalid("weights");
    }
    const auto& matrix = data.at("check_matrix");
    const auto& parity = data.at("check_parity");
    if (matrix.size() != 96 || parity.size() != 96) invalid("check matrix");
    for (int r = 0; r < 96; ++r) {
        if (matrix[r].size() != kPayloadBits) invalid("check_matrix");
        std::array<uint64_t, 5> row{};
        for (int c = 0; c < kPayloadBits; ++c) {
            const int v = matrix[r][c].get<int>();
            if (v != 0 && v != 1) invalid("check_matrix");
            if (v) row[c >> 6] |= uint64_t{1} << (c & 63);
        }
        layout.matrix_.push_back(row);
        const int p = parity[r].get<int>();
        if (p != 0 && p != 1) invalid("check_parity");
        layout.parity_.push_back(p);
    }
    return layout;
}

bool RalcwiLayout::check_ok(const uint8_t* payload) const {
    std::array<uint64_t, 5> bits{};
    for (int c = 0; c < kPayloadBits; ++c)
        if (bit_of(payload, c)) bits[c >> 6] |= uint64_t{1} << (c & 63);
    for (size_t r = 0; r < matrix_.size(); ++r) {
        int parity = 0;
        for (int w = 0; w < 5; ++w) parity ^= __popcnt64(matrix_[r][w] & bits[w]) & 1;
        if (parity != parity_[r]) return false;
    }
    return true;
}

int RalcwiLayout::level_bit_position(int subframe, int bit) const {
    for (int k = 0; k < 5; ++k)
        if (level_weights_[k] == (1 << bit)) return positions_[subframe][7 + k];
    return -1;
}

void RalcwiLayout::inputs(const uint8_t* payload, float* out) const {
    for (int s = 0; s < kSubframes; ++s) {
        float* row = out + static_cast<size_t>(s) * kInputSize;
        for (int c = 0; c < kPayloadBits; ++c) row[c] = static_cast<float>(bit_of(payload, c) * 2 - 1);
        int selected[27];
        for (int i = 0; i < 27; ++i) selected[i] = bit_of(payload, positions_[s][i]);
        int pitch = 0, level = 0;
        for (int i = 0; i < 5; ++i) {
            pitch += selected[i] * pitch_weights_[i];
            level += selected[7 + i] * level_weights_[i];
        }
        const int index = pitch * 4 + 2 * selected[5] + selected[6];
        float* fields = row + kPayloadBits;
        for (int i = 0; i < 27; ++i) fields[i] = static_cast<float>(selected[i]) * 2.f - 1.f;
        fields[27] = static_cast<float>(index / 127.0) * 2.f - 1.f;
        fields[28] = static_cast<float>(level / 31.0) * 2.f - 1.f;
        float* position = fields + kFields;
        for (int p = 0; p < kSubframes; ++p) position[p] = p == s ? 1.f : 0.f;
    }
}

}  // namespace t98::audio
