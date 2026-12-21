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
#include "speech.hpp"

#include <algorithm>
#include <cstdlib>
#include <set>

extern "C" {
#include "ambe2.h"
#include "secret.h"
}

namespace t98 {
namespace keytool {

namespace {

struct Decoder {
    ambe2_decoder* handle = ambe2_create();
    ~Decoder() { if (handle) ambe2_destroy(handle); }
};

int t49_q(int j) { return j < 39 ? j / 3 + 18 * (j % 3) : 13 + (j - 39) / 2 + 18 * ((j - 39) % 2); }

// fec_demod_to_2450_payload: the 9-byte block -> 7 bytes of 49 parameter bits in ThumbDV order (zeros when the block cannot be read)
std::string payload_2450(const std::string& nine) {
    const FecReport report = fec_hard(nine);
    std::string out(7, '\0');
    if (!report.ok) return out;
    int p[49], pos = 0;
    static const int widths[4] = {12, 12, 11, 14};
    for (int w = 0; w < 4; ++w) for (int k = 0; k < widths[w]; ++k) p[pos++] = static_cast<int>((report.u[w] >> (widths[w] - 1 - k)) & 1);
    for (int j = 0; j < 49; ++j) if (p[t49_q(j)]) out[static_cast<std::size_t>(j >> 3)] = static_cast<char>(static_cast<unsigned char>(out[static_cast<std::size_t>(j >> 3)]) | (0x80 >> (j & 7)));
    return out;
}

// one frame of one stream; a frame the decoder refuses counts as a lost one, as IndependentAmbe._run does. action < 0: none; the pitch index of a voiced frame in *pitch
void decode(Decoder& d, const std::uint8_t* data, int len, int format, int quality_mode, int e0, int e1, int failure, int* action, int* pitch) {
    std::int16_t pcm[160];
    ambe2_meta meta{};
    int rc = ambe2_decode(d.handle, data, len, format, quality_mode, e0, e1, failure, pcm, nullptr, &meta);
    if (rc != AMBE2_OK) rc = ambe2_decode_missing(d.handle, pcm, nullptr, &meta);
    *action = rc == AMBE2_OK ? meta.action : -1;
    *pitch = rc == AMBE2_OK && meta.has_b ? meta.b[0] : 0;
}

// the metas of frames decoded with a key: [(is voice, pitch index)]
void decode_frames(const std::vector<std::string>& frames, std::size_t first, std::size_t last, std::uint32_t key, std::vector<std::pair<bool, int>>& metas) {
    Decoder decoder;
    std::uint8_t pn[196];
    if (key && t98_secret_pn(key >> 15, key & 0x7fff, pn)) return;
    for (std::size_t f = first; f < last; ++f) {
        const std::string& burst = frames[f];
        if (burst.size() != 36) continue;
        std::uint8_t clear[28];
        if (key) {
            std::uint8_t packed[28];
            for (int b = 0; b < 4; ++b) { const std::string p = payload_2450(burst.substr(static_cast<std::size_t>(b) * 9, 9)); std::copy(p.begin(), p.end(), packed + b * 7); }
            if (t98_secret_xor(packed, pn, clear)) continue;
        }
        for (int b = 0; b < 4; ++b) {
            int action = -1, pitch = 0;
            const std::string raw = burst.substr(static_cast<std::size_t>(b) * 9, 9);
            if (key) {
                const FecReport report = fec_hard(raw);
                std::uint8_t data[7];
                std::copy(clear + b * 7, clear + b * 7 + 6, data);
                data[6] = clear[b * 7 + 6] & 0x80;
                decode(decoder, data, 7, AMBE2_T49, AMBE2_Q_REPORTED, report.e0, report.e1, report.failure ? 1 : 0, &action, &pitch);
            } else {
                decode(decoder, reinterpret_cast<const std::uint8_t*>(raw.data()), 9, AMBE2_DIBIT36, AMBE2_Q_FROM_FEC, 0, 0, 0, &action, &pitch);
            }
            metas.emplace_back(action == AMBE2_ACT_VOICE, pitch);
        }
    }
}

}  // namespace

Speech speech_likeness(const FramesView& view, std::uint32_t key) {
    std::set<std::size_t> boundary_set(view.boundaries.begin(), view.boundaries.end());
    boundary_set.insert(0);
    boundary_set.insert(view.frames.size());
    const std::vector<std::size_t> boundaries(boundary_set.begin(), boundary_set.end());
    double same = 0;
    long long total = 0;
    for (std::size_t i = 0; i + 1 < boundaries.size(); ++i) {
        std::size_t start = boundaries[i];
        const std::size_t stop = boundaries[i + 1];
        const std::size_t floor = view.frames.size() > kSpeechCheckFrames ? view.frames.size() - kSpeechCheckFrames : 0;
        start = std::max(start, floor);
        if (stop <= start) continue;
        std::vector<std::pair<bool, int>> metas;
        decode_frames(view.frames, start, stop, key, metas);
        long long pairs = 0, close = 0;
        for (std::size_t m = 0; m + 1 < metas.size(); ++m)
            if (metas[m].first && metas[m + 1].first) { ++pairs; close += std::abs(metas[m].second - metas[m + 1].second) <= 3; }
        const double value = pairs ? static_cast<double>(close) / static_cast<double>(pairs) : 0.0;
        same += value * static_cast<double>(pairs);
        total += pairs;
    }
    return {total ? same / static_cast<double>(total) : 0.0, total};
}

bool insufficient_speech(const VerifiedCandidate& c) { return !c.speech || c.pairs < 10; }

std::vector<VerifiedCandidate> verify_candidates(const FramesView& frames, const std::vector<RankedKey>& candidates) {
    std::vector<VerifiedCandidate> out;
    for (const auto& c : candidates) {
        const Speech s = speech_likeness(frames, c.key);
        VerifiedCandidate v;
        v.key = c.key; v.match = c.match; v.score = c.score; v.pairs = s.pairs;
        if (s.pairs >= kSpeechMinPairs) v.speech = s.value;
        out.push_back(v);
    }
    std::vector<std::size_t> order(out.size());
    for (std::size_t i = 0; i < order.size(); ++i) order[i] = i;
    std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) { return -(out[a].speech ? *out[a].speech : -1.0) < -(out[b].speech ? *out[b].speech : -1.0); });
    std::vector<VerifiedCandidate> ordered;
    for (const std::size_t i : order) ordered.push_back(out[i]);
    return ordered;
}

}  // namespace keytool
}  // namespace t98
