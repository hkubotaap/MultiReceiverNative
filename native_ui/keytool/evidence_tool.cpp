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
// keytool_evidence: stdin {"raw", "edu", "scans": [count...]} -> after each scan the runs, the blocks (limit 2, 4 and 8), the verification frames and the metrics of the RecordingEvidence.
// tests/test_keytool_evidence_native.py compares them with core.secret.recording_evidence.
#include <iostream>
#include <iterator>

#include "edu_summary.hpp"
#include "evidence.hpp"
#include "json.hpp"
#include "offline_render.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
std::string hex(const std::string& bytes) { static const char* d = "0123456789abcdef"; std::string out; for (unsigned char c : bytes) { out.push_back(d[c >> 4]); out.push_back(d[c & 15]); } return out; }
std::string bit_text(const std::string& bits) { std::string out; for (char c : bits) out.push_back(c ? '1' : '0'); return out; }
}  // namespace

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
        json steps = json::array();
        for (const auto& count : request["scans"]) {
            evidence.scan(count.get<std::size_t>());
            json step;
            json runs = json::array();
            for (const auto& r : evidence.runs()) { json bits = json::array(); for (const auto& b : r.bits) bits.push_back(bit_text(b)); runs.push_back({r.start, r.stop, bits}); }
            step["runs"] = runs;
            for (const std::size_t limit : {2, 4, 8}) { json blocks = json::array(); for (const auto& b : evidence.blocks(limit)) blocks.push_back(bit_text(b)); step["blocks" + std::to_string(limit)] = blocks; }
            const FramesView view = evidence.verification_frames();
            json frames = json::array();
            for (const auto& f : view.frames) frames.push_back(hex(f));
            step["verification"] = {frames, std::vector<std::size_t>(view.boundaries.begin(), view.boundaries.end())};
            const Metrics m = evidence.metrics();
            step["metrics"] = {{"scanned", m.scanned}, {"total", m.total}, {"aligned", m.aligned}, {"complete", m.complete}, {"good_frames20", m.good_frames20}, {"voice_frames20", m.voice_frames20}, {"good_bursts80", m.good_bursts80}, {"longest_run80", m.longest_run80}, {"model_blocks", m.model_blocks}};
            steps.push_back(step);
        }
        std::cout << json{{"ok", true}, {"aligned", evidence.aligned()}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
