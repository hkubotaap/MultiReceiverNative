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
// core/analysis/recording_quality.py in C++: the summary of a recording's edu (jsonl) rows that the recording list and the info panel show: control (SACCH CRC and RICH parity)
// reception, voice slots, the user and maker codes, the secret state signalled by the control, and the internal gaps (burst numbers the receiver missed).
// parse_summary follows the Python's json and type rules (a bool is an int; only `type(x) is int` counts as an int) and returns nullopt where the Python does (unreadable or
// not UTF-8; a SACCH/RICH field that is neither empty nor an object). tests/test_keytool_edu_native.py.
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <utility>

#include "json.hpp"

namespace t98 {
namespace keytool {

struct EduSummary {
    long long tot = 0, okc = 0, okp = 0, voice = 0, traffic = 0, bursts = 0, lost = 0, max_missed = 0, missed_unknown = 0, malformed = 0;
    std::optional<long long> uc, mk;
    std::optional<bool> sec, rsec;       // sec: the control says secret; rsec: the DJ-DP10 secondary control signature
    bool ext = false;                    // signalled as 拡張秘話
    std::optional<double> crc_pct;
    nlohmann::ordered_json to_json() const;   // the Python summary dict, same keys and order
};

// summarize_rows over the text of a jsonl (the BOM already removed): nullopt when a row's sacch / rich is neither empty nor an object
std::optional<EduSummary> summarize_text(const std::string& text);
std::optional<EduSummary> parse_summary(const std::string& path);

// gap_values: (loss percent, longest gap ms); both empty when the log cannot measure them. expected_frames: the burst count the recording's length implies, when known.
std::pair<std::optional<double>, std::optional<long long>> gap_values(const std::optional<EduSummary>& summary, std::optional<long long> expected_frames = std::nullopt);

}  // namespace keytool
}  // namespace t98
