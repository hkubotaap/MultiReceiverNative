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
#include "series_search.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

extern "C" {
#include "secret.h"
}

namespace t98 {
namespace keytool {

namespace {

constexpr int kThumbDv[49] = {0, 18, 36, 1, 19, 37, 2, 20, 38, 3, 21, 39, 4, 22, 40, 5, 23, 41, 6, 24, 42, 7, 25, 43, 8, 26, 44, 9, 27, 45, 10, 28, 46, 11, 29, 47, 12, 30, 48, 13, 31, 14, 32, 15, 33, 16, 34, 17, 35};
constexpr double kDefaultThreshold = 40.0, kDefaultMargin = 20.0;
constexpr int kBits = 49, kBlockBits = 980;

struct Session {
    t98_secret_context* handle = t98_secret_create();
    ~Session() { if (handle) t98_secret_destroy(handle); }
};

std::uint32_t pack_key(std::uint32_t series, std::uint32_t code) { return code ? (series << 15) | code : 0; }

// the PN of a key, split into four frames of 49 bits and put in ThumbDV order (generate_pn_sequence_196(key).reshape(4, 49)[:, THUMBDV_MAP])
std::vector<std::uint8_t> mask_of(std::uint32_t key) {
    std::uint8_t pn[196];
    if (t98_secret_pn(key >> 15, key & 0x7fff, pn)) throw std::runtime_error("invalid key");
    std::vector<std::uint8_t> mask(196);
    for (int frame = 0; frame < 4; ++frame) for (int j = 0; j < kBits; ++j) mask[static_cast<std::size_t>(frame * kBits + j)] = pn[frame * kBits + kThumbDv[j]];
    return mask;
}

LinearSnapshot snapshot(const Session& session, double threshold, double margin) {
    t98_secret_candidate found[5];
    t98_secret_counts counts{};
    if (t98_secret_rank(session.handle, -1, found, &counts)) throw std::runtime_error("the privacy search failed");
    LinearSnapshot out;
    for (std::uint32_t i = 0; i < counts.candidate_count && i < 5; ++i) out.candidates.push_back({found[i].series, found[i].code, found[i].evidence});
    if (!out.candidates.empty()) {
        const auto& top = out.candidates.front();
        out.margin = top.score - (out.candidates.size() > 1 ? out.candidates[1].score : 0.0);
        out.score = top.score;
        out.candidate_series = top.series;
        out.candidate = top.code;
        if (top.score >= threshold && out.margin >= margin) { out.series = top.series; out.code = top.code; }
    }
    return out;
}

// one burst (4 x 49 bits) at a time, the continuity broken between blocks
void add_blocks(Session& session, const std::vector<std::string>& blocks, int bursts_per_block_hint) {
    (void)bursts_per_block_hint;
    for (const auto& block : blocks) {
        t98_secret_boundary(session.handle);
        const std::size_t bursts = block.size() / (4 * kBits);
        for (std::size_t b = 0; b < bursts; ++b)
            if (t98_secret_add(session.handle, reinterpret_cast<const std::uint8_t*>(block.data()) + b * 4 * kBits, 1, nullptr)) throw std::runtime_error("invalid burst for the privacy search");
    }
}

bool model_blocks(const std::vector<std::string>& blocks) {
    return blocks.size() >= 2 && std::all_of(blocks.begin(), blocks.end(), [](const std::string& b) { return b.size() == kBlockBits; });
}

}  // namespace

SeriesResult SeriesSearch::score(const std::vector<std::string>& blocks, bool force, double threshold, double margin) const {
    Session session;
    if (!session.handle) throw std::runtime_error("cannot allocate the privacy search context");
    add_blocks(session, blocks, 5);
    SeriesResult result;
    result.linear = snapshot(session, threshold, 0.0);
    std::vector<std::uint32_t> keys;
    for (const auto& c : result.linear->candidates) if (c.score >= threshold && (!force || c.code != 0)) keys.push_back(pack_key(c.series, c.code));
    if (!keys.empty() && blocks.size() >= 2) {
        std::vector<std::vector<std::uint8_t>> masks;
        for (const std::uint32_t key : keys) masks.push_back(mask_of(key));
        std::vector<std::vector<float>> values(keys.size());
        for (const auto& block : blocks) {
            std::vector<float> inputs(keys.size() * kBlockBits);
            for (std::size_t k = 0; k < keys.size(); ++k) for (int i = 0; i < kBlockBits; ++i) inputs[k * kBlockBits + static_cast<std::size_t>(i)] = static_cast<float>(static_cast<std::uint8_t>(block[static_cast<std::size_t>(i)]) ^ masks[k][static_cast<std::size_t>(i % 196)]);
            const auto logits = hybrid_->logits(inputs.data(), static_cast<int>(keys.size()));
            for (std::size_t k = 0; k < keys.size(); ++k) {
                const float value = logits[k * 2] - logits[k * 2 + 1];
                if (!std::isfinite(value)) throw std::runtime_error("Hybrid produced non-finite logits");
                values[k].push_back(value);
            }
        }
        for (std::size_t k = 0; k < keys.size(); ++k) {
            float sum = 0;
            int positive = 0;
            for (const float v : values[k]) { sum += v; positive += v > 0; }
            RankedKey r;
            r.key = keys[k];
            r.score = static_cast<double>(sum / static_cast<float>(values[k].size()));
            r.positive_blocks = positive;
            r.match = static_cast<double>(positive) / static_cast<double>(values[k].size());   // np.mean(values > 0)
            result.candidates.push_back(r);
        }
        std::sort(result.candidates.begin(), result.candidates.end(), [](const RankedKey& a, const RankedKey& b) { return a.score != b.score ? a.score > b.score : a.key < b.key; });
    }
    if (!result.candidates.empty()) {
        const RankedKey& top = result.candidates.front();
        const double runner = result.candidates.size() > 1 ? std::max(0.0, result.candidates[1].score) : 0.0;
        const int needed = std::max(2, static_cast<int>(std::ceil(2.0 * static_cast<double>(blocks.size()) / 3.0)));
        result.accepted = top.score > 0 && top.score - runner >= margin && top.positive_blocks >= needed;
        if (result.accepted) result.key = top.key;
    }
    return result;
}

SeriesResult SeriesSearch::score_recording(const std::vector<std::string>& blocks, bool force) const {
    if (model_blocks(blocks)) return score(blocks, force);
    SeriesResult result;
    std::vector<const std::string*> groups;
    bool any_four = false;
    for (const auto& b : blocks) { if (b.empty() || b.size() % (4 * kBits)) { if (b.empty()) return result; throw std::runtime_error("a short run is not whole bursts"); } groups.push_back(&b); any_four = any_four || b.size() / (4 * kBits) >= 4; }
    if (groups.empty() || !any_four) return result;
    Session session;
    if (!session.handle) throw std::runtime_error("cannot allocate the privacy search context");
    add_blocks(session, blocks, 0);
    result.linear = snapshot(session, kDefaultThreshold, kDefaultMargin);
    for (const auto& c : result.linear->candidates) {
        if (c.score < kDefaultThreshold || (force && c.code == 0)) continue;
        const std::uint32_t key = pack_key(c.series, c.code);
        const auto mask = mask_of(key);
        long long same = 0, total = 0;
        for (const auto* group : groups) {   // clear = group ^ mask, as rows of 49 bits; the neighbouring rows that agree
            const std::size_t rows = group->size() / kBits;
            std::vector<std::uint8_t> clear(group->size());
            for (std::size_t i = 0; i < group->size(); ++i) clear[i] = static_cast<std::uint8_t>(static_cast<std::uint8_t>((*group)[i]) ^ mask[i % 196]);
            for (std::size_t r = 1; r < rows; ++r) for (int j = 0; j < kBits; ++j) same += clear[r * kBits + static_cast<std::size_t>(j)] == clear[(r - 1) * kBits + static_cast<std::size_t>(j)];
            total += static_cast<long long>(rows - 1) * kBits;
        }
        RankedKey r;
        r.key = key; r.score = c.score; r.match = static_cast<double>(same) / static_cast<double>(total);
        result.candidates.push_back(r);
    }
    result.accepted = result.linear->code.has_value() && !(force && *result.linear->code == 0);
    if (result.accepted) result.key = pack_key(*result.linear->series, *result.linear->code);
    result.verification = "linear";
    return result;
}

SeriesResult SeriesSearch::check_recording_key(const std::vector<std::string>& all, std::uint32_t key) const {
    SeriesResult rejected;
    rejected.verification = "registered";
    std::vector<std::string> blocks(all.begin(), all.begin() + static_cast<std::ptrdiff_t>(std::min<std::size_t>(4, all.size())));
    if (!key || blocks.size() < 2 || std::any_of(blocks.begin(), blocks.end(), [](const std::string& b) { return b.size() != kBlockBits; })) return rejected;
    const auto mask = mask_of(key);
    std::vector<std::string> clear;
    long long same = 0;
    for (const auto& b : blocks) {
        std::string c(b.size(), 0);
        for (std::size_t i = 0; i < b.size(); ++i) c[i] = static_cast<char>(static_cast<std::uint8_t>(b[i]) ^ mask[i % 196]);
        for (std::size_t r = 1; r < 20; ++r) for (int j = 0; j < kBits; ++j) same += c[r * kBits + static_cast<std::size_t>(j)] == c[(r - 1) * kBits + static_cast<std::size_t>(j)];
        clear.push_back(std::move(c));
    }
    const long long total = static_cast<long long>(clear.size()) * 19 * kBits;
    const double evidence = t98_secret_evidence(2 * same - total, static_cast<std::uint64_t>(total));
    if (evidence < kDefaultThreshold + kDefaultMargin) return rejected;
    std::vector<float> inputs(clear.size() * kBlockBits);
    for (std::size_t k = 0; k < clear.size(); ++k) for (int i = 0; i < kBlockBits; ++i) inputs[k * kBlockBits + static_cast<std::size_t>(i)] = static_cast<float>(clear[k][static_cast<std::size_t>(i)]);
    const auto logits = hybrid_->logits(inputs.data(), static_cast<int>(clear.size()));
    std::vector<float> values;
    for (std::size_t k = 0; k < clear.size(); ++k) { const float v = logits[k * 2] - logits[k * 2 + 1]; if (!std::isfinite(v)) throw std::runtime_error("Hybrid produced non-finite logits"); values.push_back(v); }
    float sum = 0;
    int positives = 0;
    for (const float v : values) { sum += v; positives += v > 0; }
    const double score = static_cast<double>(sum / static_cast<float>(values.size()));
    const bool accepted = score >= 6.0 && positives >= std::max(2, static_cast<int>(std::ceil(2.0 * static_cast<double>(clear.size()) / 3.0)));
    SeriesResult out;
    out.verification = "registered";
    out.evidence = evidence;
    RankedKey c;
    c.key = key; c.score = score; c.positive_blocks = positives; c.match = static_cast<double>(positives) / static_cast<double>(clear.size());
    out.candidates.push_back(c);
    out.accepted = accepted;
    if (accepted) out.key = key;
    return out;
}

std::vector<RankedKey> SeriesSearch::search_all_series(const std::vector<std::string>& blocks, bool force, SeriesResult& result) const {
    result = score_recording(blocks, force);
    std::vector<RankedKey> out;
    for (const auto& c : result.candidates) if (c.key != 0 || result.accepted) out.push_back(c);
    return out;
}

}  // namespace keytool
}  // namespace t98
