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
// keytool_timeline: stdin {"raw", "edu"} -> {"aligned", "loss_pct", "max_gap_ms", "lost", "duration_ms", "runs": [[start, end, state]]}.
// tests/test_keytool_timeline_native.py compares it with core.analysis.recording_quality.analyze_frames.
#include <iostream>
#include <iterator>

#include "edu_summary.hpp"
#include "json.hpp"
#include "offline_render.hpp"
#include "quality_timeline.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        RawRecording raw = read_raw(request["raw"].get<std::string>());
        if (!raw.error.empty()) { std::cout << json{{"ok", false}, {"error", raw.error}}.dump() << std::endl; return 0; }
        std::vector<json> rows;
        long long malformed = 0;
        const std::string edu = request.value("edu", std::string());
        if (!edu.empty()) { const auto loaded = load_edu_rows(edu); if (loaded) rows = *loaded; const auto summary = parse_summary(edu); if (summary) malformed = summary->malformed; }
        RecordingEvidence evidence(raw.frames, rows, malformed);
        const Timeline t = analyze_timeline(evidence, malformed);
        json runs = json::array();
        for (const auto& r : t.runs) runs.push_back({r.start, r.end, slot_state_name(r.state)});
        std::cout << json{{"ok", true}, {"aligned", t.aligned}, {"loss_pct", t.loss_pct ? json(*t.loss_pct) : json()}, {"max_gap_ms", t.max_gap_ms ? json(*t.max_gap_ms) : json()},
                          {"lost", t.lost ? json(*t.lost) : json()}, {"duration_ms", t.duration_ms}, {"runs", runs}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
