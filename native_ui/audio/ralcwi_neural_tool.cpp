/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_ralcwi_neural <onnxruntime.dll> <model.onnx> <layout.json> <packets.bin> <out.pcm> [features.f32 valid.bin]
// packets.bin: N x 36 bytes. out.pcm: N*640 int16, then the 240-sample tail. features.f32: N x 4 x 321 float32 (the network's
// inputs), valid.bin: N bytes (the empirical parity check). Prints the time per packet. Differential test: app/tests/test_ralcwi_neural_native.py
#include <chrono>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <iterator>

#include "ralcwi_layout.hpp"
#include "ralcwi_neural.hpp"

using t98::audio::NeuralVocoder;
using t98::audio::RalcwiLayout;

static std::wstring widen(const char* text) {
    return std::wstring(text, text + std::char_traits<char>::length(text));   // paths are ASCII in the tests
}

int main(int argc, char** argv) {
    if (argc != 6 && argc != 8) { std::fprintf(stderr, "usage: audio_ralcwi_neural dll model layout.json packets.bin out.pcm [features.f32 valid.bin]\n"); return 2; }
    try {
        const RalcwiLayout layout = RalcwiLayout::load(widen(argv[3]));
        NeuralVocoder vocoder(widen(argv[1]), widen(argv[2]));
        std::ifstream in(argv[4], std::ios::binary);
        const std::string raw((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        if (raw.empty() || raw.size() % RalcwiLayout::kPayloadBytes) { std::fprintf(stderr, "packets.bin size is not a whole number of packets\n"); return 2; }
        const size_t packets = raw.size() / RalcwiLayout::kPayloadBytes;
        std::ofstream out(argv[5], std::ios::binary);
        std::ofstream features, valid;
        if (argc == 8) { features.open(argv[6], std::ios::binary); valid.open(argv[7], std::ios::binary); }
        std::vector<float> inputs(static_cast<size_t>(RalcwiLayout::kSubframes) * RalcwiLayout::kInputSize);
        double milliseconds = 0;
        for (size_t p = 0; p < packets; ++p) {
            const auto* payload = reinterpret_cast<const uint8_t*>(raw.data() + p * RalcwiLayout::kPayloadBytes);
            const auto begin = std::chrono::steady_clock::now();
            layout.inputs(payload, inputs.data());
            const auto pcm = vocoder.feed(inputs.data());
            milliseconds += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - begin).count();
            for (float v : pcm) { const short s = NeuralVocoder::to_pcm(v); out.write(reinterpret_cast<const char*>(&s), 2); }
            if (argc == 8) {
                features.write(reinterpret_cast<const char*>(inputs.data()), static_cast<std::streamsize>(inputs.size() * sizeof(float)));
                valid.put(layout.check_ok(payload) ? 1 : 0);
            }
        }
        for (float v : vocoder.finish()) { const short s = NeuralVocoder::to_pcm(v); out.write(reinterpret_cast<const char*>(&s), 2); }
        std::printf("packets %zu, %.2f ms per packet\n", packets, milliseconds / static_cast<double>(packets));
    } catch (const std::exception& e) { std::fprintf(stderr, "error: %s\n", e.what()); return 1; }
    return 0;
}
