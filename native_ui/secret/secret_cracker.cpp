/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "secret_cracker.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <stdexcept>

#include "onnxruntime/onnxruntime_c_api.h"

extern "C" {
#include "secret.h"
}

namespace t98 {
namespace secret {

namespace {
// core/crypto/secret_voice.THUMBDV_MAP
constexpr int kThumbDv[49] = {0, 18, 36, 1, 19, 37, 2, 20, 38, 3, 21, 39, 4, 22, 40, 5, 23, 41, 6, 24, 42, 7, 25, 43, 8, 26, 44, 9, 27, 45, 10, 28, 46, 11, 29, 47, 12, 30, 48, 13, 31, 14, 32, 15, 33, 16, 34, 17, 35};
constexpr double kThreshold = 20.0, kMargin = 6.0;   // SeriesSearch.score

struct Context {   // one linear-search session
    t98_secret_context* handle = t98_secret_create();
    ~Context() { if (handle) t98_secret_destroy(handle); }
};

std::uint32_t pack_key(std::uint32_t series, std::uint32_t code) { return code ? (series << 15) | code : 0; }

struct Ranked { std::uint32_t key; double score; int positive; };
}  // namespace

struct HybridModel::Impl {
    HMODULE dll = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSessionOptions* options = nullptr;
    OrtSession* session = nullptr;
    OrtMemoryInfo* memory = nullptr;
    std::string input_name, output_name;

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
    std::string name_of(bool input) const {
        OrtAllocator* allocator = nullptr;
        check(api->GetAllocatorWithDefaultOptions(&allocator));
        char* name = nullptr;
        check(input ? api->SessionGetInputName(session, 0, allocator, &name) : api->SessionGetOutputName(session, 0, allocator, &name));
        std::string text = name;
        check(api->AllocatorFree(allocator, name));
        return text;
    }
};

HybridModel::HybridModel(const std::wstring& runtime_dll, const std::wstring& model_path, int threads) : impl_(std::make_unique<Impl>()) {
    Impl& s = *impl_;
    s.dll = LoadLibraryExW(runtime_dll.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!s.dll) throw std::runtime_error("onnxruntime.dll could not be loaded");
    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
    const auto get_base = reinterpret_cast<GetApiBase>(GetProcAddress(s.dll, "OrtGetApiBase"));
    if (!get_base) throw std::runtime_error("OrtGetApiBase is missing");
    s.api = get_base()->GetApi(ORT_API_VERSION);
    if (!s.api) throw std::runtime_error("onnxruntime does not provide C API version " + std::to_string(ORT_API_VERSION));
    s.check(s.api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "secret", &s.env));
    s.check(s.api->CreateSessionOptions(&s.options));
    s.check(s.api->SetIntraOpNumThreads(s.options, threads));
    s.check(s.api->CreateSession(s.env, model_path.c_str(), s.options, &s.session));
    s.check(s.api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &s.memory));
    s.input_name = s.name_of(true);
    s.output_name = s.name_of(false);
}

HybridModel::~HybridModel() = default;

std::vector<float> HybridModel::logits(const float* inputs, int count) const {
    const Impl& s = *impl_;
    const std::int64_t shape[2] = {count, kBlockBits};
    OrtValue* in = nullptr;
    OrtValue* out = nullptr;
    struct Release { const OrtApi* api; OrtValue** in; OrtValue** out; ~Release() { if (*in) api->ReleaseValue(*in); if (*out) api->ReleaseValue(*out); } } release{s.api, &in, &out};
    s.check(s.api->CreateTensorWithDataAsOrtValue(s.memory, const_cast<float*>(inputs), sizeof(float) * count * kBlockBits, shape, 2, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in));
    const char* input_names[1] = {s.input_name.c_str()};
    const char* output_names[1] = {s.output_name.c_str()};
    s.check(s.api->Run(s.session, nullptr, input_names, &in, 1, output_names, 1, &out));
    float* data = nullptr;
    s.check(s.api->GetTensorMutableData(out, reinterpret_cast<void**>(&data)));
    return std::vector<float>(data, data + static_cast<std::size_t>(count) * 2);
}

SecretCracker::SecretCracker(std::shared_ptr<HybridModel> hybrid, std::size_t limit) : hybrid_(std::move(hybrid)), cache_limit_(limit) {}

// _burst_payload_to_raw_bits + _payload_to_blocks: four 7-byte frames per burst, the first 49 bits (MSB first) of each; blocks are taken tail first
std::vector<std::vector<std::uint8_t>> SecretCracker::payload_to_blocks(const std::string& payload, int burst_count) {
    std::vector<std::vector<std::uint8_t>> bursts;   // 4 x 49 bits each
    for (int index = 0; index < burst_count; ++index) {
        std::vector<std::uint8_t> bits(kFramesPerBurst * kBitsPerFrame, 0);
        const std::size_t base = static_cast<std::size_t>(index) * kBurstBytes;
        for (int frame = 0; frame < kFramesPerBurst; ++frame)
            for (int bit = 0; bit < kBitsPerFrame; ++bit) {
                const std::size_t byte = base + static_cast<std::size_t>(frame) * 7 + bit / 8;
                // a short payload leaves the missing bytes out, as the slice of the Python does (the bits of a frame then fall short and numpy would refuse them)
                bits[frame * kBitsPerFrame + bit] = byte < payload.size() ? static_cast<std::uint8_t>((static_cast<unsigned char>(payload[byte]) >> (7 - bit % 8)) & 1) : 0;
            }
        bursts.push_back(std::move(bits));
    }
    std::vector<std::vector<std::uint8_t>> blocks;
    int end = burst_count;
    while (end >= kBurstsPerBlock && blocks.size() < 2) {
        std::vector<std::uint8_t> block;
        for (int i = end - kBurstsPerBlock; i < end; ++i) block.insert(block.end(), bursts[i].begin(), bursts[i].end());
        blocks.push_back(std::move(block));
        end -= kBurstsPerBlock;
    }
    return blocks;
}

// SeriesSearch.score: the linear shortlist over every series, then the hybrid network over each block with each candidate's PN removed
std::uint32_t SecretCracker::series_result(const std::vector<std::vector<std::uint8_t>>& blocks) const {
    Context session;
    if (!session.handle) throw std::runtime_error("cannot allocate the privacy search context");
    for (const auto& block : blocks) {
        t98_secret_boundary(session.handle);   // blocks may be tail-first or from separate transmissions: no transition across their boundary
        for (int burst = 0; burst < kBurstsPerBlock; ++burst)
            if (t98_secret_add(session.handle, block.data() + burst * kFramesPerBurst * kBitsPerFrame, 1, nullptr)) throw std::runtime_error("invalid burst for the privacy search");
    }
    t98_secret_candidate found[5];
    t98_secret_counts counts{};
    if (t98_secret_rank(session.handle, -1, found, &counts)) throw std::runtime_error("the privacy search failed");
    std::vector<std::uint32_t> keys;
    for (std::uint32_t i = 0; i < counts.candidate_count && i < 5; ++i)
        if (found[i].evidence >= kThreshold) keys.push_back(pack_key(found[i].series, found[i].code));
    if (keys.empty() || blocks.size() < 2) return 0;

    std::vector<std::vector<std::uint8_t>> masks;   // the PN of each key, split into four frames and put in ThumbDV order
    for (const std::uint32_t key : keys) {
        std::uint8_t pn[196];
        if (t98_secret_pn(key >> 15, key & 0x7fff, pn)) throw std::runtime_error("invalid key");
        std::vector<std::uint8_t> mask(196);
        for (int frame = 0; frame < kFramesPerBurst; ++frame)
            for (int j = 0; j < kBitsPerFrame; ++j) mask[frame * kBitsPerFrame + j] = pn[frame * kBitsPerFrame + kThumbDv[j]];
        masks.push_back(std::move(mask));
    }
    std::vector<std::vector<float>> values(keys.size());   // per key: plain - encrypted logit of each block
    for (const auto& block : blocks) {
        std::vector<float> inputs(keys.size() * kBlockBits);
        for (std::size_t k = 0; k < keys.size(); ++k)
            for (int i = 0; i < kBlockBits; ++i) inputs[k * kBlockBits + i] = static_cast<float>(block[i] ^ masks[k][i % 196]);
        const auto logits = hybrid_->logits(inputs.data(), static_cast<int>(keys.size()));
        for (std::size_t k = 0; k < keys.size(); ++k) {
            const float value = logits[k * 2] - logits[k * 2 + 1];
            if (!std::isfinite(value)) throw std::runtime_error("Hybrid produced non-finite logits");
            values[k].push_back(value);
        }
    }
    std::vector<Ranked> ranking;
    for (std::size_t k = 0; k < keys.size(); ++k) {
        float sum = 0;
        int positive = 0;
        for (const float v : values[k]) { sum += v; positive += v > 0; }
        ranking.push_back({keys[k], static_cast<double>(sum / static_cast<float>(values[k].size())), positive});   // numpy's float32 mean
    }
    std::sort(ranking.begin(), ranking.end(), [](const Ranked& a, const Ranked& b) { return a.score != b.score ? a.score > b.score : a.key < b.key; });
    const Ranked& top = ranking.front();
    const double runner = ranking.size() > 1 ? std::max(0.0, ranking[1].score) : 0.0;
    const int needed = std::max(2, static_cast<int>(std::ceil(2.0 * static_cast<double>(blocks.size()) / 3.0)));
    const bool accepted = top.score > 0 && top.score - runner >= kMargin && top.positive >= needed;
    return accepted ? top.key : 0;
}

Resolution SecretCracker::resolve_blocks(std::uint32_t current_key, const std::vector<std::vector<std::uint8_t>>& blocks) {
    const std::uint32_t key = series_result(blocks);
    int source = kResultNone;
    if (key) {
        source = key == current_key ? kResultCurrentKey : std::find(cache_.begin(), cache_.end(), key) != cache_.end() ? kResultGlobalCache : kResultFullSearch;
        cache_.erase(std::remove(cache_.begin(), cache_.end(), key), cache_.end());   // _remember_key
        cache_.insert(cache_.begin(), key);
        if (cache_.size() > cache_limit_) cache_.resize(cache_limit_);
    }
    return {key, source, cache_};
}

Resolution SecretCracker::resolve_key(std::uint32_t current_key, const std::string& payload, int burst_count) {
    return resolve_blocks(current_key, payload_to_blocks(payload, burst_count));
}

}  // namespace secret
}  // namespace t98
