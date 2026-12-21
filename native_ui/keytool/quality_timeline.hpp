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
// core/analysis/recording_quality.analyze_frames (the AMBE+2 part) in C++: the recording's timeline in 20 ms slots, with the lost bursts
// (missed counts), non-voice slots, FEC failures and the slots the receiver muted or repeated. Only FEC: no synthesis, key guess or AGC.
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "evidence.hpp"

namespace t98 {
namespace keytool {

enum class SlotState { Received, Missing, FecBad, Suppressed, NonVoice, Unknown };
const char* slot_state_name(SlotState state);   // the Python's state names: received, missing, fec_bad, suppressed, nonvoice, unknown
const char* slot_state_label(SlotState state);  // 受信, 内部欠落, ...

struct TimelineRun { long long start = 0, end = 0; SlotState state = SlotState::Received; };   // 20 ms slots

struct Timeline {
    bool aligned = false;
    std::vector<TimelineRun> runs;
    long long duration_ms = 0;
    std::optional<double> loss_pct;            // lost bursts of all (None when old logs or unaligned side data)
    std::optional<long long> max_gap_ms;
    std::optional<long long> lost;             // lost 80 ms frames
};

// `evidence` holds the frames and F = 1 rows of the recording; `malformed` the edu lines that did not read. Empty runs when not aligned.
Timeline analyze_timeline(RecordingEvidence& evidence, long long malformed);

}  // namespace keytool
}  // namespace t98
