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
// core/secret/recording_evidence.py in C++: the FEC evidence of one recording for the key search: each block's FEC report (the soft-decision codeword of the edu row when it has one),
// the clean voice bursts as 4 x 49 bits, their runs, the 5-burst model blocks and the frames the speech check uses. Scanned from the newest burst back, a few at a time.
// Replayed against the Python (tests/test_keytool_evidence_native.py).
#pragma once
#include <cstdint>
#include <optional>
#include <set>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace keytool {

struct FecReport { std::uint32_t u[4] = {0, 0, 0, 0}; int e0 = 0, e1 = 0; bool failure = false; bool ok = false; };
FecReport fec_hard(const std::string& nine);                                   // FEC-HARD-P23-v1 of one 9-byte block (ambe2_fec)
std::optional<FecReport> fec_soft(const std::string& hard, const std::string& soft);   // soft_fec_decode; nullopt when the soft codeword is not valid for this block
bool fec_bad(const FecReport& report);                                         // RecordingEvidence.bad
std::string clean_bits(const FecReport (&reports)[4]);                         // 4 x 49 bits (0/1 bytes) of four reports: info49_to_t49(u_to_info49(u))

using Bits = std::vector<std::uint8_t>;   // n bursts x 4 x 49 bits, one byte per bit

struct VoiceRun { std::size_t start = 0, stop = 0; std::vector<std::string> bits; };   // one 196-byte string per burst

struct FramesView {   // VerificationFrames: raw voice runs; decoding must restart at each boundary
    std::vector<std::string> frames;
    std::set<std::size_t> boundaries{0};
};

struct Metrics { std::size_t scanned = 0, total = 0; bool aligned = false, complete = false; std::size_t good_frames20 = 0, voice_frames20 = 0, good_bursts80 = 0, longest_run80 = 0, model_blocks = 0; std::optional<double> loss_pct; };

class RecordingEvidence {
public:
    // rows: the F = 1 edu rows of the recording; malformed: the edu lines that did not read
    RecordingEvidence(std::vector<std::string> frames, std::vector<nlohmann::ordered_json> rows, long long malformed);
    bool aligned() const { return aligned_; }
    const std::vector<std::string>& frames() const { return frames_; }
    // inspect the next `count` bursts back from the newest; true while something was left to inspect
    bool scan(std::size_t count = 64);
    bool complete() const { return cursor_ == 0; }
    std::vector<VoiceRun> runs() const;
    // the model blocks (20 x 49 bits each as 980 bytes), newest first; short runs when fewer than two blocks
    std::vector<std::string> blocks(std::size_t limit = 8) const;
    FramesView verification_frames(std::size_t limit = 64) const;
    Metrics metrics() const;
    std::size_t scanned() const { return scanned_.size(); }
    // the FEC report of one block (soft when the row has the codeword)
    FecReport report(std::size_t index, std::size_t block);
    const std::vector<nlohmann::ordered_json>& rows() const { return rows_; }
private:
    std::vector<std::string> frames_;
    std::vector<nlohmann::ordered_json> rows_;
    bool aligned_ = false;
    std::optional<double> loss_pct_;
    std::map<std::pair<std::size_t, std::size_t>, FecReport> fec_;
    std::map<std::size_t, std::string> bits_;   // burst -> 196 bits
    std::set<std::size_t> scanned_;
    std::size_t cursor_ = 0;
};

}  // namespace keytool
}  // namespace t98
