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
// keytool_recsearch: stdin {"dll", "model", "target": {raw, edu}, "pool": [{raw, edu}], "preferred_key", "force", "user_code"} -> the SearchOutcome of RecordingSearch.run with a fixed clock (no time limits),
// the pool given as a fixed list. tests/test_keytool_recsearch_native.py compares it with core.secret.recording_search.
#include <iostream>
#include <iterator>

#include "edu_summary.hpp"
#include "json.hpp"
#include "offline_render.hpp"
#include "recording_search.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
std::wstring wide(const std::string& s) { return std::wstring(s.begin(), s.end()); }
std::shared_ptr<RecordingEvidence> evidence_of(const json& item) {
    RawRecording raw = read_raw(item["raw"].get<std::string>());
    if (!raw.error.empty()) throw std::runtime_error(raw.error);
    std::vector<json> rows;
    long long malformed = 0;
    const std::string edu = item.value("edu", std::string());
    if (!edu.empty()) { const auto loaded = load_edu_rows(edu); if (loaded) rows = *loaded; const auto summary = parse_summary(edu); if (summary) malformed = summary->malformed; }
    return std::make_shared<RecordingEvidence>(raw.frames, rows, malformed);
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        SeriesSearch series(std::make_shared<t98::secret::HybridModel>(wide(request["dll"].get<std::string>()), wide(request["model"].get<std::string>()), 2));
        auto target = evidence_of(request["target"]);
        std::size_t next = 0;
        const json pool = request["pool"];
        PoolSources provider = [&](std::string* path) -> std::shared_ptr<RecordingEvidence> {
            if (next >= pool.size()) return nullptr;
            const json& item = pool[next++];
            *path = item["raw"].get<std::string>();
            return evidence_of(item);
        };
        std::vector<std::string> phases;
        RecordingSearch search(series, [&](const std::string& phase, const std::string&, long long, long long) { phases.push_back(phase); }, nullptr, [] { return 0.0; });
        const long long uc = request.value("user_code", -1LL);
        const SearchOutcome outcome = search.run(*target, request.value("preferred_key", 0u), request.value("force", false), true, false, uc >= 0 ? std::optional<long long>(uc) : std::nullopt, provider);
        json candidates = json::array();
        for (const auto& c : outcome.candidates) candidates.push_back({c.key, c.match, c.score, c.speech ? json(*c.speech) : json(nullptr), c.pairs});
        json out = {{"ok", true}, {"key", outcome.key ? json(*outcome.key) : json(nullptr)}, {"play", outcome.play}, {"checked", outcome.checked}, {"blocks", outcome.blocks}, {"reason", outcome.reason}, {"sources", outcome.sources}, {"candidates", candidates},
                    {"metrics", {{"scanned", outcome.metrics.scanned}, {"total", outcome.metrics.total}, {"good_bursts80", outcome.metrics.good_bursts80}, {"longest_run80", outcome.metrics.longest_run80}, {"model_blocks", outcome.metrics.model_blocks}}},
                    {"speech_score", outcome.speech_score ? json(*outcome.speech_score) : json(nullptr)}, {"speech_pairs", outcome.speech_pairs}, {"phases", phases}};
        std::cout << out.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
