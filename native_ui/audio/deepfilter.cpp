/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "deepfilter.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <stdexcept>

#include "onnxruntime/onnxruntime_c_api.h"

namespace t98 {
namespace audio {

namespace {
constexpr double kTargetRms = 2000.0, kLevelFloor = 8.0, kLevelDecay = 0.99, kMinGain = 1.0, kMaxGain = 100.0, kPeakLimit = 0.9 * 32767;
}  // namespace

struct DeepFilterModel::Impl {
    HMODULE dll = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSessionOptions* options = nullptr;
    OrtSession* session = nullptr;
    OrtMemoryInfo* memory = nullptr;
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
};

DeepFilterModel::DeepFilterModel(const std::wstring& runtime_dll, const std::wstring& model_path) : impl_(std::make_unique<Impl>()) {
    Impl& s = *impl_;
    s.dll = LoadLibraryExW(runtime_dll.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!s.dll) throw std::runtime_error("onnxruntime.dll could not be loaded");
    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
    const auto get_base = reinterpret_cast<GetApiBase>(GetProcAddress(s.dll, "OrtGetApiBase"));
    if (!get_base) throw std::runtime_error("OrtGetApiBase is missing");
    s.api = get_base()->GetApi(ORT_API_VERSION);
    if (!s.api) throw std::runtime_error("onnxruntime does not provide C API version " + std::to_string(ORT_API_VERSION));
    s.check(s.api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "deepfilter", &s.env));
    s.check(s.api->CreateSessionOptions(&s.options));
    s.check(s.api->SetIntraOpNumThreads(s.options, 1));   // one stream: keep the receiver's cores free
    s.check(s.api->SetInterOpNumThreads(s.options, 1));
    s.check(s.api->SetSessionExecutionMode(s.options, ORT_SEQUENTIAL));
    s.check(s.api->CreateSession(s.env, model_path.c_str(), s.options, &s.session));
    s.check(s.api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &s.memory));
}

DeepFilterModel::~DeepFilterModel() = default;

void DeepFilterModel::run(const float* frame, std::vector<float>& states, float atten, float* out) const {
    const Impl& s = *impl_;
    const std::int64_t frame_shape[1] = {DeepFilter::kHop}, state_shape[1] = {DeepFilter::kStateSize};
    OrtValue* in[3] = {nullptr, nullptr, nullptr};
    OrtValue* result[3] = {nullptr, nullptr, nullptr};
    struct Release { const OrtApi* api; OrtValue** in; OrtValue** out; ~Release() { for (int i = 0; i < 3; ++i) { if (in[i]) api->ReleaseValue(in[i]); if (out[i]) api->ReleaseValue(out[i]); } } } release{s.api, in, result};
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, const_cast<float*>(frame), sizeof(float) * DeepFilter::kHop, frame_shape, 1, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[0]));
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, states.data(), sizeof(float) * states.size(), state_shape, 1, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[1]));
    float limit = atten;
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, &limit, sizeof(float), nullptr, 0, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[2]));   // a scalar
    static const char* const input_names[3] = {"input_frame", "states", "atten_lim_db"};
    static const char* const output_names[3] = {"enhanced_audio_frame", "new_states", "lsnr"};
    s.check(s.api->Run(s.session, nullptr, input_names, in, 3, output_names, 3, result));
    float *enhanced = nullptr, *next = nullptr;
    s.check(s.api->GetTensorMutableData(result[0], reinterpret_cast<void**>(&enhanced)));
    s.check(s.api->GetTensorMutableData(result[1], reinterpret_cast<void**>(&next)));
    std::copy(enhanced, enhanced + DeepFilter::kHop, out);
    std::copy(next, next + DeepFilter::kStateSize, states.begin());
}

DeepFilter::DeepFilter(std::shared_ptr<DeepFilterModel> model, float atten) : model_(std::move(model)), atten_(atten), state_(kStateSize, 0.f), gains_(kDelay, 1.f), out_(kHop, 0.f) {}

// _Leveller.gains: lift-only gain for each block (the loudest 20 ms sets the level; a louder onset lowers the gain at once; never past 90 % of full scale)
std::vector<float> DeepFilter::Leveller::gains(const std::vector<float>& x) {
    const std::size_t frames = x.size() / 960;
    double loudest = 0;
    for (std::size_t f = 0; f < frames; ++f) {
        double sum = 0;
        for (std::size_t i = 0; i < 960; ++i) sum += static_cast<double>(x[f * 960 + i]) * x[f * 960 + i];
        loudest = std::max(loudest, std::sqrt(sum / 960));
    }
    if (loudest > kLevelFloor) { level = has_level ? std::max(loudest, level * kLevelDecay) : loudest; has_level = true; }
    double target = has_level ? std::min(kMaxGain, std::max(kMinGain, kTargetRms / level)) : 1.0;
    float peak = 0;
    for (const float v : x) peak = std::max(peak, std::fabs(v));
    if (peak > 0) target = std::max(kMinGain, std::min(target, kPeakLimit / peak));
    std::vector<float> ramp(x.size());
    if (target <= gain) std::fill(ramp.begin(), ramp.end(), static_cast<float>(target));   // louder onset: lower at once
    else for (std::size_t i = 0; i < x.size(); ++i) ramp[i] = static_cast<float>(gain + (target - gain) * static_cast<double>(i) / static_cast<double>(x.size()));
    gain = target;
    return ramp;
}

// feed levelled samples (PCM units) with their gains; the finished hops are appended to the output with each sample's gain undone
void DeepFilter::run(const std::vector<float>& x, const std::vector<float>& gains) {
    pending_.insert(pending_.end(), x.begin(), x.end());
    gains_.insert(gains_.end(), gains.begin(), gains.end());
    const std::size_t hops = pending_.size() / kHop;
    if (!hops) return;
    std::vector<float> frame(kHop), enhanced(kHop);
    for (std::size_t k = 0; k < hops; ++k) {
        for (int i = 0; i < kHop; ++i) frame[i] = pending_[k * kHop + i] / 32768.0f;
        model_->run(frame.data(), state_, atten_, enhanced.data());
        for (int i = 0; i < kHop; ++i) {   // output sample n is input sample n - DELAY: undo that sample's gain
            out_.push_back(enhanced[i] * 32768.0f / gains_.front());
            gains_.pop_front();
        }
    }
    pending_.erase(pending_.begin(), pending_.begin() + static_cast<std::ptrdiff_t>(hops * kHop));
}

std::string DeepFilter::take(std::size_t n) {
    std::string bytes(n * 2, 0);
    for (std::size_t i = 0; i < n; ++i) {
        float v = 0;
        if (!out_.empty()) { v = out_.front(); out_.pop_front(); }
        const float r = std::min(32767.f, std::max(-32768.f, std::nearbyint(v)));   // numpy rint: half to even
        const std::int16_t sample = static_cast<std::int16_t>(r);
        bytes[i * 2] = static_cast<char>(sample & 0xff);
        bytes[i * 2 + 1] = static_cast<char>((sample >> 8) & 0xff);
    }
    return bytes;
}

std::string DeepFilter::process(const std::string& pcm) {
    const std::size_t n = pcm.size() / 2;
    if (!n) return "";
    std::vector<float> x(n);
    for (std::size_t i = 0; i < n; ++i) x[i] = static_cast<float>(static_cast<std::int16_t>(static_cast<std::uint16_t>(static_cast<unsigned char>(pcm[i * 2]) | (static_cast<unsigned char>(pcm[i * 2 + 1]) << 8))));
    const std::vector<float> g = leveller_.gains(x);
    std::vector<float> levelled(n);
    for (std::size_t i = 0; i < n; ++i) levelled[i] = x[i] * g[i];
    run(levelled, g);
    return take(n);
}

// the delayed tail of what was processed (about 40 ms), pushed out with silence
std::string DeepFilter::flush() {
    const std::size_t tail = out_.size() + pending_.size() + kDelay;
    const std::size_t n = (pending_.size() + kDelay + kHop - 1) / kHop * kHop - pending_.size();
    run(std::vector<float>(n, 0.f), std::vector<float>(n, static_cast<float>(leveller_.gain)));
    std::string bytes = take(std::min(tail, out_.size()));
    out_.assign(kHop, 0.f);   // the rest is processed silence; restore the slack
    return bytes;
}

}  // namespace audio
}  // namespace t98
