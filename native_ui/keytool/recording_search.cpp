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
#include "recording_search.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <map>
#include <set>

extern "C" {
#include "secret.h"
}

namespace t98 {
namespace keytool {

namespace {
std::string format1(double v) { char out[32]; std::snprintf(out, sizeof out, "%.1f", v); return out; }
std::uint32_t pack_key(std::uint32_t series, std::uint32_t code) { return code ? (series << 15) | code : 0; }
}  // namespace

bool supports_key(const RecordingEvidence& evidence, std::uint32_t key, const SeriesSearch& search) {
    std::uint8_t pn[196];
    if (t98_secret_pn(key >> 15, key & 0x7fff, pn)) return false;
    static const int thumb[49] = {0, 18, 36, 1, 19, 37, 2, 20, 38, 3, 21, 39, 4, 22, 40, 5, 23, 41, 6, 24, 42, 7, 25, 43, 8, 26, 44, 9, 27, 45, 10, 28, 46, 11, 29, 47, 12, 30, 48, 13, 31, 14, 32, 15, 33, 16, 34, 17, 35};
    std::vector<std::uint8_t> mask(196);
    for (int f = 0; f < 4; ++f) for (int j = 0; j < 49; ++j) mask[static_cast<std::size_t>(f * 49 + j)] = pn[f * 49 + thumb[j]];
    long long same = 0, total = 0;
    std::vector<std::string> windows;
    for (const auto& run : evidence.runs()) {
        std::string clear;   // the rows of 49 bits: the run's bursts with the mask removed
        for (const auto& burst : run.bits) for (std::size_t i = 0; i < burst.size(); ++i) clear.push_back(static_cast<char>(static_cast<std::uint8_t>(burst[i]) ^ mask[i % 196]));
        const std::size_t rows = clear.size() / 49;
        for (std::size_t r = 1; r < rows; ++r) for (std::size_t j = 0; j < 49; ++j) same += clear[r * 49 + j] == clear[(r - 1) * 49 + j];
        total += static_cast<long long>(rows > 0 ? rows - 1 : 0) * 49;
        if (rows >= 20 && windows.size() < 4) windows.push_back(clear.substr(clear.size() - 980));
    }
    if (total < 10 * 49) return false;
    const double score = t98_secret_evidence(2 * same - total, static_cast<std::uint64_t>(total));
    if (score >= 40.0) return true;
    if (score < 20.0 || windows.empty()) return false;
    std::vector<float> inputs;
    for (const auto& w : windows) for (const char c : w) inputs.push_back(static_cast<float>(c));
    const auto logits = search.hybrid_logits(inputs, static_cast<int>(windows.size()));
    std::vector<float> margins;
    for (std::size_t k = 0; k < windows.size(); ++k) { const float m = logits[k * 2] - logits[k * 2 + 1]; if (!std::isfinite(m)) throw std::runtime_error("Hybrid produced non-finite margins"); margins.push_back(m); }
    float sum = 0;
    int positives = 0;
    for (const float m : margins) { sum += m; positives += m > 0; }
    return static_cast<double>(sum / static_cast<float>(margins.size())) >= 6.0 && positives * 3 >= 2 * static_cast<int>(margins.size());
}

RecordingSearch::RecordingSearch(const SeriesSearch& search, Progress progress, std::function<bool()> cancelled, Clock clock)
    : search_(search), progress_(std::move(progress)), cancelled_(std::move(cancelled)), clock_(std::move(clock)) {
    if (!clock_) clock_ = [] { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); };
    started_ = clock_();
}

void RecordingSearch::report(const std::string& phase, const std::string& message, long long done, long long total) {
    if (cancelled_ && cancelled_()) throw CancelledError();
    if (progress_) progress_(phase, message, done, total);
}

void RecordingSearch::scan(RecordingEvidence& evidence, std::size_t count, int source_number) {
    const std::string phase = source_number ? "pool_quality" : "quality";
    const std::string message = source_number ? "補完録音" + std::to_string(source_number) + "の正常音声を確認中（80msバースト）" : "必要な正常音声と途中欠落を確認中（80msバースト）";
    report(phase, message, static_cast<long long>(evidence.scanned()), static_cast<long long>(evidence.frames().size()));
    evidence.scan(count);
    if (cancelled_ && cancelled_()) throw CancelledError();
}

std::vector<RankedKey> RecordingSearch::search(const std::vector<std::string>& blocks, bool force, SeriesResult& last) {
    if (cancelled_ && cancelled_()) throw CancelledError();
    if (blocks.empty()) { last = SeriesResult{}; return {}; }
    auto found = search_.search_all_series(blocks, force, last);
    if (cancelled_ && cancelled_()) throw CancelledError();
    return found;
}

RecordingSearch::Checked RecordingSearch::check_speech(RecordingEvidence& target, const RankedKey& candidate) {
    const FramesView frames = target.verification_frames();
    const std::vector<std::size_t> boundaries(frames.boundaries.begin(), frames.boundaries.end());
    auto found = std::find_if(verified_.begin(), verified_.end(), [&](const Verified& v) { return v.key == candidate.key && v.frames == frames.frames && v.boundaries == boundaries; });
    if (found == verified_.end()) {
        report("verify", "候補の鍵を選択した録音で音声検証中…");
        const auto checked = verify_candidates(frames, {candidate});
        verified_.push_back({candidate.key, frames.frames, boundaries, checked.empty() ? VerifiedCandidate{candidate.key, candidate.match, candidate.score, std::nullopt, 0} : checked.front()});
        found = verified_.end() - 1;
    }
    const VerifiedCandidate& c = found->result;
    const long long pairs = c.speech ? c.pairs : 0;
    report("verify", "音声検証：有声比較対" + std::to_string(pairs) + "対（最低10対）");
    return {c, c.speech.has_value() && *c.speech >= kSpeechOk && pairs >= 10};
}

SearchOutcome RecordingSearch::run(RecordingEvidence& target, std::uint32_t preferred_key, bool force, bool autoplay, bool manual_pool, std::optional<long long> user_code, const PoolSources& pool) {
    SearchOutcome outcome;
    scan(target);
    std::set<std::pair<std::size_t, std::vector<std::vector<std::size_t>>>> tried;
    SeriesResult latest;
    std::optional<std::pair<std::uint32_t, VerifiedCandidate>> local_confirmed;

    auto finish = [&](std::optional<std::uint32_t> key, const std::string& reason, const VerifiedCandidate* checked, const std::vector<std::string>& sources) {
        outcome.key = key;
        outcome.play = autoplay && key.has_value();
        outcome.reason = reason;
        outcome.metrics = target.metrics();
        outcome.sources = sources;
        if (checked) {
            std::vector<VerifiedCandidate> merged{*checked};
            for (const auto& c : outcome.candidates) if (c.key != checked->key) merged.push_back(c);
            outcome.candidates = std::move(merged);
            outcome.checked = true;
        }
        const VerifiedCandidate* voice = nullptr;
        for (const auto& c : outcome.candidates) if (c.speech) { voice = &c; break; }
        if (!voice && !outcome.candidates.empty()) voice = &outcome.candidates.front();
        if (voice) { outcome.speech_score = voice->speech; outcome.speech_pairs = voice->speech ? voice->pairs : 0; }
        report(key ? "ready" : "held", reason);
        return outcome;
    };

    auto blocks = target.blocks(4);
    if (preferred_key && !blocks.empty() && !force && !manual_pool) {
        report("registered", "登録済みの鍵を正常な音声区間で確認中…", 0, static_cast<long long>(std::min<std::size_t>(4, blocks.size())));
        const SeriesResult result = search_.check_recording_key(blocks, preferred_key);
        if (cancelled_ && cancelled_()) throw CancelledError();
        if (result.accepted) {
            const RankedKey& candidate = result.candidates.front();
            const Checked c = check_speech(target, candidate);
            if (c.good) { outcome.blocks = std::min<std::size_t>(4, blocks.size()); return finish(preferred_key, "登録済みの鍵と音声を確認。先頭から再生します。", &c.candidate, {}); }
        }
        report("route", "登録済みの鍵は適合・証拠が不十分。通常秘話・拡張秘話を確認します。");
    }

    // grow the inspected part only when the existing evidence cannot decide
    while (true) {
        for (const std::size_t limit : {2, 4, 8}) {
            blocks = target.blocks(limit);
            std::vector<std::vector<std::size_t>> shapes;
            for (const auto& b : blocks) shapes.push_back({b.size() / 49});
            const auto signature = std::make_pair(target.metrics().scanned, shapes);
            if (blocks.empty() || tried.count(signature)) continue;
            tried.insert(signature);
            outcome.blocks = blocks.size();
            report("local", "この録音の正常区間で通常秘話・拡張秘話を探索中…", static_cast<long long>(blocks.size()), static_cast<long long>(std::max(limit, blocks.size())));
            const auto candidates = search(blocks, force, latest);
            outcome.candidates.clear();
            for (const auto& c : candidates) outcome.candidates.push_back({c.key, c.match, c.score, std::nullopt, 0});
            if (latest.accepted && latest.key) {
                const std::uint32_t key = *latest.key;
                if (key == 0 && !manual_pool) return finish(0, "正常区間で平文を確認。再生します。", nullptr, {});
                const auto found = std::find_if(candidates.begin(), candidates.end(), [&](const RankedKey& c) { return c.key == key; });
                if (found != candidates.end()) {
                    const Checked c = check_speech(target, *found);
                    std::vector<VerifiedCandidate> merged{c.candidate};
                    for (const auto& other : candidates) if (other.key != key) merged.push_back({other.key, other.match, other.score, std::nullopt, 0});
                    outcome.candidates = std::move(merged);
                    outcome.checked = true;
                    if (c.good && !manual_pool) return finish(key, "鍵と選択した録音の音声を確認。先頭から再生します。", &c.candidate, {});
                    if (c.good) local_confirmed = std::make_pair(key, c.candidate);
                }
            }
            if (manual_pool) break;
        }
        const Metrics metrics = target.metrics();
        if (target.complete() || metrics.scanned >= kMaxLocalBursts || manual_pool || clock_() - started_ > 0.4) break;
        scan(target);
    }

    const Metrics metrics = target.metrics();
    const std::string loss = "不明";
    std::string loss_text = loss;
    {   // the loss of the whole recording: gap_values(summary, len(frames))
        long long bursts = 0, lost = 0, unknown = 0;
        bool measurable = target.aligned();
        if (measurable) {
            for (const auto& row : target.rows()) {
                const auto m = row.find("missed");
                const bool known = m != row.end() && m->is_number_integer() && m->get<long long>() >= 0;
                unknown += !known;
                if (bursts && known) lost += m->get<long long>();
                ++bursts;
            }
            if (!bursts || unknown) measurable = false;
        }
        if (measurable) loss_text = format1(100.0 * static_cast<double>(lost) / static_cast<double>(bursts + lost)) + "%";
    }
    const std::string reason = "確認" + std::to_string(metrics.scanned) + "/" + std::to_string(metrics.total) + "バースト中、正常音声" + std::to_string(metrics.good_bursts80) + "・最長" + std::to_string(metrics.longest_run80) + "連続／欠落" + loss_text + "。同じCH＋UCの録音を確認します。";
    report("route", reason);
    if (!user_code || *user_code < 0 || *user_code > 511) return finish(std::nullopt, "UCが不明のため同じCH＋UCの自動補完を行えません。候補は手動で試聴できます。", nullptr, {});
    if (!pool) return finish(std::nullopt, "単体の証拠が不足し、補完録音を取得できません。", nullptr, {});

    const double deadline = clock_() + kPoolSeconds;
    std::map<std::uint32_t, std::vector<std::string>> groups;
    std::set<std::uint32_t> discovered;
    std::vector<std::string> seen_sources;
    std::map<std::uint32_t, int> confirmations;
    for (std::size_t number = 1; number <= kMaxSources; ++number) {
        if (cancelled_ && cancelled_()) throw CancelledError();
        if (clock_() >= deadline) break;
        std::string path;
        const std::shared_ptr<RecordingEvidence> source = pool(&path);
        if (!source) break;
        seen_sources.push_back(path);
        report("pool", "近い時刻の補完録音を確認中（上限" + std::to_string(kMaxSources) + "件）", static_cast<long long>(number), static_cast<long long>(kMaxSources));
        scan(*source, 64, static_cast<int>(number));
        const auto source_blocks = source->blocks(8);
        SeriesResult result;
        auto candidates = search(source_blocks, force, result);
        std::optional<std::uint32_t> key = result.accepted ? result.key : std::nullopt;
        // weak short calls may add evidence only to the same independently suggested key, keeping both recording and temporal boundaries
        std::optional<std::uint32_t> suggested;
        if (result.linear && result.linear->candidate) suggested = pack_key(*result.linear->candidate_series, *result.linear->candidate);
        const std::optional<std::uint32_t> group_key = key ? key : suggested;
        if (group_key && !source_blocks.empty()) {
            auto& combined = groups[*group_key];
            combined.insert(combined.end(), source_blocks.begin(), source_blocks.end());
            if (!key && combined.size() > source_blocks.size()) {
                const std::vector<std::string> head(combined.begin(), combined.begin() + static_cast<std::ptrdiff_t>(std::min<std::size_t>(8, combined.size())));
                candidates = search(head, force, result);
                key = result.accepted ? result.key : std::nullopt;
            }
        }
        if (key) { discovered.insert(*key); ++confirmations[*key]; }
        if (!key || *key == 0) continue;
        const auto found = std::find_if(candidates.begin(), candidates.end(), [&](const RankedKey& c) { return c.key == *key; });
        if (found == candidates.end()) continue;
        Checked checked = check_speech(target, *found);
        while (insufficient_speech(checked.candidate) && !target.complete() && clock_() < deadline && target.metrics().scanned < kMaxTargetVerifyBursts) {
            scan(target);   // more target audio can resolve a lack of voice pairs; more copies of the key from other calls cannot
            checked = check_speech(target, *found);
        }
        std::vector<VerifiedCandidate> merged{checked.candidate};
        for (const auto& c : outcome.candidates) if (c.key != *key) merged.push_back(c);
        outcome.candidates = std::move(merged);
        outcome.checked = true;
        outcome.blocks = std::max(outcome.blocks, source_blocks.size());
        if (checked.good && supports_key(target, *key, search_)) return finish(*key, "補完" + std::to_string(number) + "件と選択した録音の音声で鍵を確認。先頭から再生します。", &checked.candidate, seen_sources);
        if (insufficient_speech(checked.candidate) && target.complete() && confirmations[*key] >= 2) break;
    }

    std::string why;
    if (discovered.size() > 1) why = "同じCH＋UCで異なる鍵の候補が競合しています。自動再生を保留しました。";
    else if (local_confirmed) return finish(local_confirmed->first, "選択した録音では鍵と音声を確認済みです。候補から試聴できます。", &local_confirmed->second, seen_sources);
    else if (!discovered.empty()) {
        if (!outcome.candidates.empty() && !insufficient_speech(outcome.candidates.front())) why = *outcome.candidates.front().speech < 0.45 ? "補完録音では鍵候補を確認。元録音の音声検証が低スコアのため、自動再生を保留しました。" : "補完録音では鍵候補を確認。元録音で鍵の適合を確認できず、自動再生を保留しました。";
        else why = "補完録音では鍵候補を確認。元録音は有声比較対が不足し、自動再生を保留しました。";
    } else if (seen_sources.empty()) why = "単体の証拠が不足し、同じCH＋UCの補完録音がありません。";
    else why = "補完" + std::to_string(seen_sources.size()) + "件を確認しましたが鍵を確定できません。候補は手動で試聴できます。";
    return finish(std::nullopt, why, nullptr, seen_sources);
}

}  // namespace keytool
}  // namespace t98
