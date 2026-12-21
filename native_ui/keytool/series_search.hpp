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
// core/secret/series_search.SeriesSearch in C++: the linear shortlist over all series (the C engine, core/crypto/native/secret.c) verified by the hybrid network, in the three forms the
// recording tool uses: score (two or more 5-burst model blocks), score_recording (short clean runs when there are not two blocks) and check_recording_key (a registered key against the blocks).
// Blocks are bit strings, one byte per bit, n x 49 each (20 x 49 for a model block). Replayed against the Python (tests/test_keytool_search_native.py).
#pragma once
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "secret_cracker.hpp"

namespace t98 {
namespace keytool {

struct LinearCandidate { std::uint32_t series = 0, code = 0; double score = 0; };
struct LinearSnapshot {
    std::optional<std::uint32_t> series, code;                  // the accepted one (score and lead enough)
    std::optional<std::uint32_t> candidate_series, candidate;   // the best one, accepted or not
    double score = 0, margin = 0;
    std::vector<LinearCandidate> candidates;
};
struct RankedKey { std::uint32_t key = 0; double score = 0; double match = 0; int positive_blocks = -1; };
struct SeriesResult {
    std::optional<std::uint32_t> key;          // the adopted key (0 = plain); nullopt = none
    std::vector<RankedKey> candidates;         // best first
    std::optional<LinearSnapshot> linear;
    bool accepted = false;
    std::string verification;                  // "linear", "registered" or ""
    std::optional<double> evidence;            // check_recording_key
};

class SeriesSearch {
public:
    explicit SeriesSearch(std::shared_ptr<secret::HybridModel> hybrid) : hybrid_(std::move(hybrid)) {}
    SeriesResult score(const std::vector<std::string>& blocks, bool force = false, double threshold = 20.0, double margin = 6.0) const;
    SeriesResult score_recording(const std::vector<std::string>& blocks, bool force = false) const;
    SeriesResult check_recording_key(const std::vector<std::string>& blocks, std::uint32_t key) const;
    // search_all_series(recording=True): (key, match, score) of every candidate, plain only when accepted
    std::vector<RankedKey> search_all_series(const std::vector<std::string>& blocks, bool force, SeriesResult& result) const;
    std::vector<float> hybrid_logits(const std::vector<float>& inputs, int count) const { return hybrid_->logits(inputs.data(), count); }
private:
    std::shared_ptr<secret::HybridModel> hybrid_;
};

}  // namespace keytool
}  // namespace t98
