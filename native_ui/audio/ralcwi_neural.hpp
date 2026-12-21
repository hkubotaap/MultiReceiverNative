/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The RALCWI neural wave vocoder (v6) from C++: the network runs in onnxruntime (C API, loaded at run time),
// the inverse FFT and the overlap-add are done here. Reference: vocoders/ralcwi_ai wave_model.py (stream_packet).
//
// One call = one 80 ms packet (4 subframes of kInputSize features) -> 640 samples, 240 samples behind the packet's own end.
// The graph comes from app/tools/export_ralcwi_onnx.py.
#pragma once

#include <memory>
#include <string>
#include <vector>

namespace t98::audio {

class NeuralVocoder {
public:
    static constexpr int kSubframes = 4;
    static constexpr int kInputSize = 321;     // 288 wire bits + 29 layout fields + 4 subframe position
    static constexpr int kPacketSamples = 640;
    static constexpr int kFftSize = 320;
    static constexpr int kHop = 80;
    static constexpr int kBins = kFftSize / 2 + 1;
    static constexpr int kFramesPerPacket = 8;
    static constexpr int kStreamDelay = kFftSize - kHop;   // 240

    // Throws std::runtime_error. runtime_dll: full path of onnxruntime.dll (version 1.30, C API 30).
    NeuralVocoder(const std::wstring& runtime_dll, const std::wstring& model_path, int threads = 1);
    ~NeuralVocoder();
    NeuralVocoder(const NeuralVocoder&) = delete;
    NeuralVocoder& operator=(const NeuralVocoder&) = delete;

    // One call's memory: the network's state and the overlap-add tail. The session is shared by all calls
    // (onnxruntime runs one session from several threads); a Stream belongs to one call.
    struct Stream {
        std::vector<float> gru, history, tail_signal, tail_weight;
        bool started = false;      // a packet has been fed since the last reset: the tail is open
        Stream();
        void reset();
    };

    // inputs: kSubframes * kInputSize floats. Returns kPacketSamples floats (-1..1 scale, not clipped).
    std::vector<float> feed(Stream& stream, const float* inputs) const;
    // The call's open kStreamDelay samples (what the next packet would have completed); the stream is then reset.
    std::vector<float> finish(Stream& stream) const;

    // The same on one internal stream (the test tool).
    void reset() { own_.reset(); }
    std::vector<float> feed(const float* inputs) { return feed(own_, inputs); }
    std::vector<float> finish() { return finish(own_); }

    static short to_pcm(float value);   // the decoder's rounding: clip to [-1, 32767/32768], x32768, round half to even

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
    Stream own_;
};

}  // namespace t98::audio
