/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// core/secret/onnx_cracker.SecretCracker (the live key search of std_t98_multi_secret_service.py) in C++: the 5-burst blocks of a request, the C linear search over all
// series (core/crypto/native/secret.c), the hybrid network in onnxruntime (C API) to verify the shortlist, the global cache of found keys.
#pragma once
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace t98 {
namespace secret {

constexpr int kResultNone = 0, kResultCurrentKey = 1, kResultGlobalCache = 2, kResultFullSearch = 3;
constexpr int kBurstBytes = 28, kBitsPerFrame = 49, kFramesPerBurst = 4, kBurstsPerBlock = 5, kBlockBits = kBurstsPerBlock * kFramesPerBurst * kBitsPerFrame;   // 980

struct Resolution {
    std::uint32_t resolved_key = 0;
    int result_source = kResultNone;
    std::vector<std::uint32_t> cache_keys;   // the global cache after this search, newest first
};

// the model that tells plain from scrambled speech: n blocks of 980 bits -> n x {plain, encrypted} logits
class HybridModel {
public:
    // Throws std::runtime_error. runtime_dll: full path of onnxruntime.dll
    HybridModel(const std::wstring& runtime_dll, const std::wstring& model_path, int threads);
    ~HybridModel();
    HybridModel(const HybridModel&) = delete;
    HybridModel& operator=(const HybridModel&) = delete;
    std::vector<float> logits(const float* inputs, int count) const;
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

class SecretCracker {
public:
    explicit SecretCracker(std::shared_ptr<HybridModel> hybrid, std::size_t global_cache_limit = 16);
    // up to two non-overlapping 5-burst blocks, newest first, as bits (20 x 49 each); empty with fewer than 5 bursts
    static std::vector<std::vector<std::uint8_t>> payload_to_blocks(const std::string& payload, int burst_count);
    Resolution resolve_key(std::uint32_t current_key, const std::string& payload, int burst_count);
    Resolution resolve_blocks(std::uint32_t current_key, const std::vector<std::vector<std::uint8_t>>& blocks);
    const std::vector<std::uint32_t>& cache() const { return cache_; }
private:
    std::uint32_t series_result(const std::vector<std::vector<std::uint8_t>>& blocks) const;   // 0: no verdict
    std::shared_ptr<HybridModel> hybrid_;
    std::size_t cache_limit_;
    std::vector<std::uint32_t> cache_;
};

}  // namespace secret
}  // namespace t98
