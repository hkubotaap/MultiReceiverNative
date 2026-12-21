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
// post_decode.IndependentCodec + pitch_continuity + key_tool.speech_likeness / verify_candidates in C++: how much a key makes the recording sound like speech. The newest SPEECH_CHECK_FRAMES frames
// are decoded with the candidate key by the independent AMBE+2 decoder (vendor/c/ambe2.c) and the share of neighbouring voiced frames whose pitch index differs by 3 or less is measured
// (right keys 0.55 to 0.71, wrong ones at most 0.33). Replayed against the Python (tests/test_keytool_speech_native.py).
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "evidence.hpp"
#include "series_search.hpp"

namespace t98 {
namespace keytool {

constexpr std::size_t kSpeechCheckFrames = 64;
constexpr double kSpeechOk = 0.45;
constexpr long long kSpeechMinPairs = 10;

struct Speech { double value = 0; long long pairs = 0; };
Speech speech_likeness(const FramesView& frames, std::uint32_t key);

struct VerifiedCandidate { std::uint32_t key = 0; double match = 0, score = 0; std::optional<double> speech; long long pairs = 0; };
// verify_candidates: [(key, match, score)] -> [(key, match, score, speech or None, pairs)] ordered by the speech value (unjudged ones keep their order)
std::vector<VerifiedCandidate> verify_candidates(const FramesView& frames, const std::vector<RankedKey>& candidates);
bool insufficient_speech(const VerifiedCandidate& c);   // no value, or fewer than 10 pairs

}  // namespace keytool
}  // namespace t98
