/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// core/secret/recording_search.RecordingSearch in C++: the key lookup of one recording: its registered key, the evidence of the recording itself and, when that cannot decide, nearby
// recordings of the same channel and user code. A key is adopted only when it passes the linear search with the hybrid network AND the speech check on the recording itself.
// Replayed against the Python (tests/test_keytool_recsearch_native.py).
#pragma once
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "evidence.hpp"
#include "series_search.hpp"
#include "speech.hpp"

namespace t98 {
namespace keytool {

struct SearchOutcome {
    std::vector<VerifiedCandidate> candidates;
    std::optional<std::uint32_t> key;
    bool play = false, checked = false;
    std::size_t blocks = 0;
    std::vector<std::string> sources;
    std::string reason;
    Metrics metrics;
    std::optional<double> speech_score;
    long long speech_pairs = 0;
};

// the recordings that can add evidence, nearest first; each call gives the next one, nullptr at the end (the pool is read lazily, only as far as it is asked)
using PoolSources = std::function<std::shared_ptr<RecordingEvidence>(std::string* path)>;

class RecordingSearch {
public:
    static constexpr std::size_t kMaxSources = 8, kMaxLocalBursts = 256, kMaxTargetVerifyBursts = 1024;
    static constexpr double kPoolSeconds = 2.0;
    using Clock = std::function<double()>;
    using Progress = std::function<void(const std::string& phase, const std::string& message, long long done, long long total)>;
    RecordingSearch(const SeriesSearch& search, Progress progress = nullptr, std::function<bool()> cancelled = nullptr, Clock clock = nullptr);
    // user_code: the recording's trusted user code (nullopt when unknown). pool: null when there is no pool provider
    SearchOutcome run(RecordingEvidence& target, std::uint32_t preferred_key, bool force, bool autoplay, bool manual_pool, std::optional<long long> user_code, const PoolSources& pool);
private:
    struct Checked { VerifiedCandidate candidate; bool good = false; };
    void report(const std::string& phase, const std::string& message, long long done = -1, long long total = -1);
    void scan(RecordingEvidence& evidence, std::size_t count = 64, int source_number = 0);
    std::vector<RankedKey> search(const std::vector<std::string>& blocks, bool force, SeriesResult& last);
    Checked check_speech(RecordingEvidence& target, const RankedKey& candidate);
    const SeriesSearch& search_;
    Progress progress_;
    std::function<bool()> cancelled_;
    Clock clock_;
    double started_ = 0;
    struct Verified { std::uint32_t key; std::vector<std::string> frames; std::vector<std::size_t> boundaries; VerifiedCandidate result; };
    std::vector<Verified> verified_;
};

struct CancelledError {};

// supports_key: an already discovered key checked against the independent received runs of the recording (it cannot discover a key by itself)
bool supports_key(const RecordingEvidence& evidence, std::uint32_t key, const SeriesSearch& search);

}  // namespace keytool
}  // namespace t98
