/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ralcwi_neural.hpp"

#include <windows.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

#include "onnxruntime/onnxruntime_c_api.h"

namespace t98::audio {

namespace {
constexpr int kLayers = 3, kHidden = 512, kBlocks = 6, kKernelHistory = 4;
constexpr double kPi = 3.14159265358979323846;
constexpr int kOverlap = NeuralVocoder::kFftSize - NeuralVocoder::kHop;
}  // namespace

struct NeuralVocoder::Impl {
    HMODULE dll = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSessionOptions* options = nullptr;
    OrtSession* session = nullptr;
    OrtMemoryInfo* memory = nullptr;

    std::vector<float> window, window_sq;
    std::vector<float> cos_table, sin_table;   // [n * kFftSize + k] folded: cos/sin(2 pi (k*n mod N) / N)

    void check(OrtStatus* status) const {
        if (!status) return;
        const std::string message = api->GetErrorMessage(status);
        api->ReleaseStatus(status);
        throw std::runtime_error("onnxruntime: " + message);
    }

    ~Impl() {
        if (api) {
            if (memory) api->ReleaseMemoryInfo(memory);
            if (session) api->ReleaseSession(session);
            if (options) api->ReleaseSessionOptions(options);
            if (env) api->ReleaseEnv(env);
        }
        if (dll) FreeLibrary(dll);
    }

    void tables() {
        const int n = NeuralVocoder::kFftSize;
        window.resize(n);
        window_sq.resize(n);
        for (int i = 0; i < n; ++i) {
            window[i] = static_cast<float>(0.5 - 0.5 * std::cos(2.0 * kPi * i / n));   // torch.hann_window(periodic=True)
            window_sq[i] = window[i] * window[i];
        }
        cos_table.resize(n);
        sin_table.resize(n);
        for (int i = 0; i < n; ++i) {
            cos_table[i] = static_cast<float>(std::cos(2.0 * kPi * i / n));
            sin_table[i] = static_cast<float>(std::sin(2.0 * kPi * i / n));
        }
    }

    // numpy irfft(n=320) of kBins bins (the imaginary parts of bin 0 and 160 are ignored), times the Hann window.
    void frame_signal(const float* re, const float* im, float* out) const {
        const int n = NeuralVocoder::kFftSize, bins = NeuralVocoder::kBins;
        for (int t = 0; t < n; ++t) {
            double sum = re[0] + ((t & 1) ? -re[bins - 1] : re[bins - 1]);
            for (int k = 1; k < bins - 1; ++k) {
                const int phase = static_cast<int>((static_cast<long long>(k) * t) % n);
                sum += 2.0 * (static_cast<double>(re[k]) * cos_table[phase] - static_cast<double>(im[k]) * sin_table[phase]);
            }
            out[t] = static_cast<float>(sum / n) * window[t];
        }
    }
};

NeuralVocoder::NeuralVocoder(const std::wstring& runtime_dll, const std::wstring& model_path, int threads)
    : impl_(std::make_unique<Impl>()) {
    Impl& s = *impl_;
    s.dll = LoadLibraryExW(runtime_dll.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!s.dll) throw std::runtime_error("onnxruntime.dll could not be loaded");
    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
    const auto get_base = reinterpret_cast<GetApiBase>(GetProcAddress(s.dll, "OrtGetApiBase"));
    if (!get_base) throw std::runtime_error("OrtGetApiBase is missing");
    s.api = get_base()->GetApi(ORT_API_VERSION);
    if (!s.api) throw std::runtime_error("onnxruntime does not provide C API version " + std::to_string(ORT_API_VERSION));
    s.check(s.api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "ralcwi", &s.env));
    s.check(s.api->CreateSessionOptions(&s.options));
    s.check(s.api->SetIntraOpNumThreads(s.options, threads));
    s.check(s.api->SetInterOpNumThreads(s.options, 1));
    s.check(s.api->CreateSession(s.env, model_path.c_str(), s.options, &s.session));
    s.check(s.api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &s.memory));
    s.tables();
}

NeuralVocoder::~NeuralVocoder() = default;

NeuralVocoder::Stream::Stream() { reset(); }

void NeuralVocoder::Stream::reset() {
    gru.assign(static_cast<size_t>(kLayers) * kHidden, 0.f);
    history.assign(static_cast<size_t>(kBlocks) * kKernelHistory * kHidden, 0.f);
    tail_signal.assign(kOverlap, 0.f);
    tail_weight.assign(kOverlap, 0.f);
    started = false;
}

std::vector<float> NeuralVocoder::feed(Stream& stream, const float* inputs) const {
    const Impl& s = *impl_;
    const int64_t in_shape[3] = {1, kSubframes, kInputSize};
    const int64_t gru_shape[3] = {kLayers, 1, kHidden};
    const int64_t history_shape[4] = {kBlocks, 1, kKernelHistory, kHidden};
    OrtValue* in[3] = {nullptr, nullptr, nullptr};
    OrtValue* out[4] = {nullptr, nullptr, nullptr, nullptr};
    struct Release {
        const OrtApi* api; OrtValue** in; OrtValue** out;
        ~Release() {
            for (int i = 0; i < 3; ++i) if (in[i]) api->ReleaseValue(in[i]);
            for (int i = 0; i < 4; ++i) if (out[i]) api->ReleaseValue(out[i]);
        }
    } release{s.api, in, out};

    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, const_cast<float*>(inputs), sizeof(float) * kSubframes * kInputSize,
                                                  in_shape, 3, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[0]));
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, stream.gru.data(), sizeof(float) * stream.gru.size(), gru_shape, 3,
                                                  ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[1]));
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, stream.history.data(), sizeof(float) * stream.history.size(), history_shape, 4,
                                                  ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[2]));
    static const char* const input_names[3] = {"inputs", "gru_state", "history"};
    static const char* const output_names[4] = {"spec_re", "spec_im", "gru_state_out", "history_out"};
    s.check(s.api->Run(s.session, nullptr, input_names, in, 3, output_names, 4, out));

    float* data[4];
    for (int i = 0; i < 4; ++i) s.check(s.api->GetTensorMutableData(out[i], reinterpret_cast<void**>(&data[i])));
    std::copy(data[2], data[2] + stream.gru.size(), stream.gru.begin());
    std::copy(data[3], data[3] + stream.history.size(), stream.history.begin());

    // The streaming overlap-add: tail + 8 new frames, weights are the summed squared windows.
    const int done = kFramesPerPacket * kHop;
    std::vector<float> buffer(kOverlap + done, 0.f), weights(kOverlap + done, 0.f), frame(kFftSize);
    std::copy(stream.tail_signal.begin(), stream.tail_signal.end(), buffer.begin());
    std::copy(stream.tail_weight.begin(), stream.tail_weight.end(), weights.begin());
    for (int f = 0; f < kFramesPerPacket; ++f) {
        s.frame_signal(data[0] + static_cast<size_t>(f) * kBins, data[1] + static_cast<size_t>(f) * kBins, frame.data());
        for (int i = 0; i < kFftSize; ++i) {
            buffer[f * kHop + i] += frame[i];
            weights[f * kHop + i] += s.window_sq[i];
        }
    }
    std::vector<float> audio(done);
    for (int i = 0; i < done; ++i) audio[i] = weights[i] > 0.1f ? buffer[i] / std::max(weights[i], 0.1f) : 0.f;
    std::copy(buffer.begin() + done, buffer.end(), stream.tail_signal.begin());
    std::copy(weights.begin() + done, weights.end(), stream.tail_weight.begin());
    stream.started = true;
    return audio;
}

std::vector<float> NeuralVocoder::finish(Stream& stream) const {
    std::vector<float> tail(kOverlap);
    for (int i = 0; i < kOverlap; ++i)
        tail[i] = stream.tail_weight[i] > 0.1f ? stream.tail_signal[i] / std::max(stream.tail_weight[i], 0.1f) : 0.f;
    stream.reset();
    return tail;
}

short NeuralVocoder::to_pcm(float value) {
    const double clipped = std::min(std::max(static_cast<double>(value), -1.0), 32767.0 / 32768.0);
    return static_cast<short>(std::nearbyint(clipped * 32768.0));
}

}  // namespace t98::audio
