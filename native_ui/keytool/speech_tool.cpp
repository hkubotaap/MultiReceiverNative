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
// keytool_speech: stdin {"raw", "edu", "keys": [int], "scan": n} -> the speech likeness (value, pairs) of the recording's verification frames and of all its frames for each key.
// tests/test_keytool_speech_native.py compares it with key_tool.speech_likeness.
#include <iostream>
#include <iterator>

#include "edu_summary.hpp"
#include "json.hpp"
#include "offline_render.hpp"
#include "speech.hpp"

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
        while (!evidence.complete()) evidence.scan(64);
        const FramesView verification = evidence.verification_frames();
        FramesView whole;
        whole.frames = raw.frames;
        json out = json::array();
        for (const auto& key : request["keys"]) {
            const auto a = speech_likeness(verification, key.get<std::uint32_t>()), b = speech_likeness(whole, key.get<std::uint32_t>());
            out.push_back({{"verification", {a.value, a.pairs}}, {"whole", {b.value, b.pairs}}});
        }
        std::cout << json{{"ok", true}, {"keys", out}, {"verification_frames", verification.frames.size()}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
