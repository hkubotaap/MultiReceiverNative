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
#include "quality_timeline.hpp"

#include <algorithm>
#include <set>

namespace t98 {
namespace keytool {

using nlohmann::ordered_json;

namespace {

const ordered_json* field(const ordered_json& o, const char* name) {
    if (!o.is_object()) return nullptr;
    const auto it = o.find(name);
    return it == o.end() ? nullptr : &*it;
}

// `type(value) is int and value >= 0`
std::optional<long long> missed_value(const ordered_json& row) {
    const auto* v = field(row, "missed");
    if (!v || !v->is_number_integer() || v->is_boolean()) return std::nullopt;
    const long long n = v->get<long long>();
    return n >= 0 ? std::optional<long long>(n) : std::nullopt;
}

// allocation(): "voice" per 20 ms block of the RICH mode (unknown when the parity failed)
bool voice_block(const ordered_json& row, int block, bool* unknown) {
    *unknown = false;
    const auto* rich = field(row, "rich");
    const auto* parity = rich ? field(*rich, "parityOK") : nullptr;
    const auto* mode = rich ? field(*rich, "M") : nullptr;
    if (!parity || !parity->is_boolean() || !parity->get<bool>() || !mode || !mode->is_number_integer() || mode->is_boolean() || mode->get<long long>() < 0 || mode->get<long long>() > 4) { *unknown = true; return false; }
    const long long m = mode->get<long long>();
    return block < 2 ? (m == 2 || m == 3) : (m == 1 || m == 3);
}

bool action_valid_name(const std::string& a) {
    static const std::set<std::string> names = {"REPEAT", "MUTED", "FORCED_MUTE", "UNAVAILABLE", "VOICE", "SILENCE", "TONE", "ZERO_TONE", "NONVOICE"};
    return names.count(a) != 0;
}
bool action_bad_name(const std::string& a) { return a == "REPEAT" || a == "MUTED" || a == "FORCED_MUTE" || a == "UNAVAILABLE"; }

}  // namespace

const char* slot_state_name(SlotState s) {
    switch (s) {
        case SlotState::Received: return "received";
        case SlotState::Missing: return "missing";
        case SlotState::FecBad: return "fec_bad";
        case SlotState::Suppressed: return "suppressed";
        case SlotState::NonVoice: return "nonvoice";
        case SlotState::Unknown: return "unknown";
    }
    return "unknown";
}

const char* slot_state_label(SlotState s) {
    switch (s) {
        case SlotState::Received: return "受信";
        case SlotState::Missing: return "内部欠落";
        case SlotState::FecBad: return "FEC信頼不可";
        case SlotState::Suppressed: return "補間・抑制";
        case SlotState::NonVoice: return "非音声";
        case SlotState::Unknown: return "割当・検査不明";
    }
    return "";
}

Timeline analyze_timeline(RecordingEvidence& evidence, long long malformed) {
    Timeline out;
    const auto& rows = evidence.rows();
    const auto& frames = evidence.frames();
    // summarize_rows: the lost bursts of the recorded frames
    long long bursts = 0, lost = 0, maximum = 0, unknown = 0;
    for (const auto& row : rows) {
        const auto* f = field(row, "F");
        if (!f || !f->is_number() || f->get<double>() != 1) continue;
        const auto missed = missed_value(row);
        if (!missed) ++unknown;
        if (bursts && missed) { lost += *missed; maximum = std::max(maximum, *missed); }
        ++bursts;
    }
    out.aligned = evidence.aligned() && rows.size() == frames.size();
    if (bursts && !unknown && !malformed && bursts == static_cast<long long>(frames.size())) {
        out.loss_pct = 100.0 * static_cast<double>(lost) / static_cast<double>(bursts + lost);
        out.max_gap_ms = 80 * maximum;
        out.lost = lost;
    }
    if (!out.aligned) return out;

    long long position = 0;
    const auto emit = [&](SlotState state, long long length = 1) {
        if (!out.runs.empty() && out.runs.back().state == state && out.runs.back().end == position) out.runs.back().end = position + length;
        else out.runs.push_back({position, position + length, state});
        position += length;
    };
    for (std::size_t index = 0; index < frames.size(); ++index) {
        const auto& row = rows[index];
        const auto missed = missed_value(row);
        if (index && missed && *missed) emit(SlotState::Missing, *missed * 4);
        std::vector<std::string> actions;
        bool actions_valid = false;
        if (const auto* playback = field(row, "playback")) {
            if (const auto* list = field(*playback, "actions"); list && list->is_array() && list->size() == 4) {
                actions_valid = true;
                for (const auto& a : *list) {
                    if (!a.is_string() || !action_valid_name(a.get<std::string>())) { actions_valid = false; break; }
                    actions.push_back(a.get<std::string>());
                }
            }
        }
        for (int block = 0; block < 4; ++block) {
            bool unknown_alloc = false;
            const bool voice = voice_block(row, block, &unknown_alloc);
            if (unknown_alloc) { emit(SlotState::Unknown); continue; }
            if (!voice) { emit(SlotState::NonVoice); continue; }
            const FecReport report = evidence.report(index, static_cast<std::size_t>(block));
            const bool bad = report.failure || report.e0 == 4 || (report.e0 >= 2 && report.e0 + report.e1 >= 6);
            const bool action_bad = actions_valid && actions[static_cast<std::size_t>(block)] != "NONVOICE" && action_bad_name(actions[static_cast<std::size_t>(block)]);
            emit(bad ? SlotState::FecBad : action_bad ? SlotState::Suppressed : SlotState::Received);
        }
    }
    out.duration_ms = position * 20;
    return out;
}

}  // namespace keytool
}  // namespace t98
