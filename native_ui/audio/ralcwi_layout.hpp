/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The empirical RALCWI packet layout (ralcwi_ai/layout.py) in C++: the wire fields of a 36-byte packet, the
// empirical parity check and the neural vocoder's input features (wave_model.packet_inputs).
// The layout is the "layout" object of the vocoder checkpoint, written as JSON by app/tools/export_ralcwi_onnx.py.
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace t98::audio {

class RalcwiLayout {
public:
    static constexpr int kPayloadBytes = 36;
    static constexpr int kPayloadBits = 288;
    static constexpr int kSubframes = 4;
    static constexpr int kFields = 29;            // 27 wire bits + pitch index / 127 + level / 31
    static constexpr int kInputSize = kPayloadBits + kFields + kSubframes;   // 321

    // Throws std::runtime_error when the file is missing or is not a valid layout (same checks as the Python Layout).
    static RalcwiLayout load(const std::wstring& json_path);

    // The empirical parity check (check_matrix . bits == check_parity, all 96 rows). payload: kPayloadBytes bytes.
    bool check_ok(const uint8_t* payload) const;
    // packet_inputs for one packet: kSubframes * kInputSize floats (wire bits as +-1, the subframe's fields as +-1, subframe position).
    void inputs(const uint8_t* payload, float* out) const;

    // The 96 check rows (288 bits each, bit c = payload bit c) and their parities: shared with the corrector.
    const std::vector<std::array<uint64_t, 5>>& matrix() const { return matrix_; }
    const std::vector<int>& parity() const { return parity_; }
    // Payload bit position of integer bit 0..4 of the subframe's level (weights 1, 2, 4, 8, 16 in any order).
    int level_bit_position(int subframe, int bit) const;

private:
    std::array<std::array<int, 27>, kSubframes> positions_{};
    std::array<int, 5> pitch_weights_{}, level_weights_{};
    std::vector<std::array<uint64_t, 5>> matrix_;     // 96 rows of 288 bits (MSB-first as in the payload)
    std::vector<int> parity_;
};

}  // namespace t98::audio
