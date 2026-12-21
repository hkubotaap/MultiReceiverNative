/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "voicefixer.hpp"

#include <windows.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>

#include "onnxruntime/onnxruntime_c_api.h"

namespace t98 {
namespace voicefixer {

namespace {

constexpr int kMels = 128;
constexpr std::size_t kSegment = 44100 * 30;

struct Runtime {
    HMODULE dll = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    ~Runtime() { if (api && env) api->ReleaseEnv(env); if (dll) FreeLibrary(dll); }
};

struct Net {
    OrtSession* session = nullptr;
    const OrtApi* api = nullptr;
    ~Net() { if (api && session) api->ReleaseSession(session); }
};

}  // namespace

struct VoiceFixerEngine::Impl {
    std::vector<Runtime*> runtimes;      // owned
    Runtime* runtime = nullptr;
    OrtMemoryInfo* memory = nullptr;
    Net stft, denoise, unet, vocoder;    // samples -> mel, mel -> (log mel pair, denoised log mel), padded pair -> residual, restored mel -> samples
    std::string backend = "CPU";
    std::string last_error;              // why the last attempt to open the networks failed

    void check(OrtStatus* status) const {
        if (!status) return;
        const std::string message = runtime->api->GetErrorMessage(status);
        runtime->api->ReleaseStatus(status);
        throw std::runtime_error("onnxruntime: " + message);
    }
    ~Impl() {
        stft = Net();
        denoise = Net(); unet = Net();
        vocoder = Net();
        if (runtime && memory) runtime->api->ReleaseMemoryInfo(memory);
        for (Runtime* r : runtimes) delete r;
    }

    // loads one onnxruntime.dll (any API version it supports, newest first)
    Runtime* load_runtime(const std::wstring& dll_path) {
        auto r = std::make_unique<Runtime>();
        r->dll = LoadLibraryExW(dll_path.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
        if (!r->dll) return nullptr;
        using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
        const auto get_base = reinterpret_cast<GetApiBase>(GetProcAddress(r->dll, "OrtGetApiBase"));
        if (!get_base) return nullptr;
        // the C API version is the minor version of the library ("1.24.4" -> 24); asking for a newer one only makes onnxruntime print complaints. The struct only grows: an older one is a prefix.
        int version = ORT_API_VERSION;
        if (const char* text = get_base()->GetVersionString()) { int major = 0, minor = 0; if (std::sscanf(text, "%d.%d", &major, &minor) == 2 && major == 1 && minor >= 17) version = std::min(version, minor); }
        r->api = get_base()->GetApi(static_cast<std::uint32_t>(version));
        if (!r->api) return nullptr;
        if (r->api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "voicefixer", &r->env)) return nullptr;
        runtimes.push_back(r.release());
        return runtimes.back();
    }

    bool open_sessions(Runtime* r, const std::wstring& dir, bool gpu) {
        runtime = r;
        stft = Net(); denoise = Net(); unet = Net(); vocoder = Net();
        if (memory) { r->api->ReleaseMemoryInfo(memory); memory = nullptr; }
        try {
            check(r->api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &memory));
            for (int which = 0; which < 4; ++which) {
                OrtSessionOptions* options = nullptr;
                check(r->api->CreateSessionOptions(&options));
                struct Release { const OrtApi* api; OrtSessionOptions* o; ~Release() { api->ReleaseSessionOptions(o); } } release{r->api, options};
                check(r->api->SetSessionExecutionMode(options, ORT_SEQUENTIAL));
                if (gpu && which >= 2) {   // only the vocoder runs on the GPU: the analysis network is rebuilt by DirectML for every new length (1 to 3 s), which costs more than the CPU takes (about 0.07 s per second of audio)
                    check(r->api->DisableMemPattern(options));   // DirectML wants it off
                    using AppendDml = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);
                    const auto append = reinterpret_cast<AppendDml>(GetProcAddress(r->dll, "OrtSessionOptionsAppendExecutionProvider_DML"));
                    if (!append) throw std::runtime_error("this onnxruntime has no DirectML");
                    check(append(options, 0));
                }
                const wchar_t* const files[4] = {L"\\voicefixer_stft.onnx", L"\\voicefixer_denoise.onnx", L"\\voicefixer_unet.onnx", L"\\voicefixer_vocoder.onnx"};
                const std::wstring path = dir + files[which];
                Net& net = which == 0 ? stft : which == 1 ? denoise : which == 2 ? unet : vocoder;
                check(r->api->CreateSession(r->env, path.c_str(), options, &net.session));
                net.api = r->api;
            }
            backend = gpu ? "DirectML（GPU）＋CPU" : "CPU";
            return true;
        } catch (const std::exception& e) {
            last_error = e.what();
            stft = Net(); denoise = Net(); unet = Net(); vocoder = Net();
            return false;
        }
    }

    // one network: `shape` is the input's; the outputs come back flat (their shapes in `out_shapes` when asked)
    std::vector<std::vector<float>> run_net(Net& net, const char* input_name, const std::vector<const char*>& output_names, const std::vector<float>& input, const std::vector<std::int64_t>& shape, std::vector<std::vector<std::int64_t>>* out_shapes = nullptr) {
        OrtValue* in = nullptr;
        check(runtime->api->CreateTensorWithDataAsOrtValue(memory, const_cast<float*>(input.data()), input.size() * sizeof(float), shape.data(), shape.size(), ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in));
        std::vector<OrtValue*> out(output_names.size(), nullptr);
        struct Release { const OrtApi* api; OrtValue* a; std::vector<OrtValue*>* b; ~Release() { if (a) api->ReleaseValue(a); for (OrtValue* v : *b) if (v) api->ReleaseValue(v); } } release{runtime->api, in, &out};
        check(runtime->api->Run(net.session, nullptr, &input_name, &in, 1, output_names.data(), output_names.size(), out.data()));
        std::vector<std::vector<float>> result;
        if (out_shapes) out_shapes->clear();
        for (OrtValue* value : out) {
            OrtTensorTypeAndShapeInfo* info = nullptr;
            check(runtime->api->GetTensorTypeAndShape(value, &info));
            size_t count = 0, rank = 0;
            check(runtime->api->GetTensorShapeElementCount(info, &count));
            check(runtime->api->GetDimensionsCount(info, &rank));
            if (out_shapes) { out_shapes->emplace_back(rank, 0); check(runtime->api->GetDimensions(info, out_shapes->back().data(), rank)); }
            runtime->api->ReleaseTensorTypeAndShapeInfo(info);
            float* data = nullptr;
            check(runtime->api->GetTensorMutableData(value, reinterpret_cast<void**>(&data)));
            result.emplace_back(data, data + count);
        }
        return result;
    }
};

VoiceFixerEngine::VoiceFixerEngine(const std::wstring& dir, const std::wstring& cpu_runtime, bool prefer_gpu) : impl_(std::make_unique<Impl>()) {
    Impl& s = *impl_;
    bool ready = false;
    if (Runtime* dml = s.load_runtime(dir + L"\\dml\\onnxruntime.dll")) {
        if (prefer_gpu) ready = s.open_sessions(dml, dir, true);
        if (!ready) ready = s.open_sessions(dml, dir, false);
    }
    if (!ready && !cpu_runtime.empty()) if (Runtime* cpu = s.load_runtime(cpu_runtime)) ready = s.open_sessions(cpu, dir, false);
    if (!ready) throw std::runtime_error("VoiceFixerのモデルを読み込めません（vocoders/voicefixer を確認してください）: " + s.last_error);
}

VoiceFixerEngine::~VoiceFixerEngine() = default;

const std::string& VoiceFixerEngine::backend() const { return impl_->backend; }

std::vector<float> VoiceFixerEngine::restore(const std::vector<float>& wav, const std::function<bool(double)>& progress) {
    Impl& s = *impl_;
    std::vector<float> result;
    result.reserve(wav.size());
    last_seconds[0] = last_seconds[1] = last_seconds[2] = 0;
    const std::size_t segments = std::max<std::size_t>(1, (wav.size() + kSegment - 1) / kSegment);
    for (std::size_t seg = 0; seg < segments; ++seg) {
        if (progress && !progress(static_cast<double>(seg) / static_cast<double>(segments))) return {};
        const std::vector<float> segment(wav.begin() + static_cast<std::ptrdiff_t>(seg * kSegment), wav.begin() + static_cast<std::ptrdiff_t>(std::min(wav.size(), (seg + 1) * kSegment)));
        if (segment.empty()) break;
        const auto t0 = std::chrono::steady_clock::now();
        std::vector<std::vector<std::int64_t>> shapes;
        const std::vector<float> noisy = s.run_net(s.stft, "wav", {"mel"}, segment, {1, static_cast<std::int64_t>(segment.size())}, &shapes)[0];
        const std::int64_t steps = shapes[0].size() == 4 ? shapes[0][2] : 0;
        const auto t1 = std::chrono::steady_clock::now();
        // the denoiser (GRU) on the whole length; then the UNet on the input padded with zeros to a multiple of 64 steps (as VoiceFixer does), which keeps the lengths DirectML sees few
        const auto denoised = s.run_net(s.denoise, "mel", {"unet_in", "x_log"}, noisy, {1, 1, steps, kMels});
        const std::int64_t padded = (steps + 63) / 64 * 64;
        std::vector<float> unet_in(static_cast<std::size_t>(2 * padded * kMels), 0.f);
        for (int channel = 0; channel < 2; ++channel)
            std::copy(denoised[0].begin() + static_cast<std::ptrdiff_t>(channel * steps * kMels), denoised[0].begin() + static_cast<std::ptrdiff_t>((channel + 1) * steps * kMels), unet_in.begin() + static_cast<std::ptrdiff_t>(channel * padded * kMels));
        const std::vector<float> residual = s.run_net(s.unet, "unet_in", {"residual"}, unet_in, {1, 2, padded, kMels})[0];
        std::vector<float> mel(static_cast<std::size_t>(steps * kMels));   // from_log(residual + x_log), at most 10^5
        for (std::size_t i = 0; i < mel.size(); ++i) mel[i] = static_cast<float>(std::pow(10.0, std::min(5.0, static_cast<double>(residual[i]) + static_cast<double>(denoised[1][i]))));
        const auto t2 = std::chrono::steady_clock::now();
        std::vector<float> out = s.run_net(s.vocoder, "mel", {"out"}, mel, {1, 1, steps, kMels})[0];
        const auto t3 = std::chrono::steady_clock::now();
        last_seconds[0] += std::chrono::duration<double>(t1 - t0).count(); last_seconds[1] += std::chrono::duration<double>(t2 - t1).count(); last_seconds[2] += std::chrono::duration<double>(t3 - t2).count();
        float peak = 0;
        for (const float v : out) peak = std::max(peak, std::fabs(v));
        if (peak > 1.0f) for (float& v : out) v /= peak;   // "unify energy"
        // frame alignment: _trim_center(out, segment)
        const std::size_t want = segment.size();
        if (out.size() > want) {
            const std::size_t diff = out.size() - want, cut = diff / 2;
            std::vector<float> aligned(out.begin() + static_cast<std::ptrdiff_t>(cut), out.end() - static_cast<std::ptrdiff_t>(cut));
            aligned.resize(std::min(aligned.size(), want));
            out = std::move(aligned);
        }
        out.resize(want, 0.f);
        result.insert(result.end(), out.begin(), out.end());
    }
    if (progress) progress(1.0);
    return result;
}

}  // namespace voicefixer
}  // namespace t98
