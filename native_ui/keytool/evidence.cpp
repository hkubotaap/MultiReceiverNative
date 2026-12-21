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
#include "evidence.hpp"

#include <algorithm>
#include <cmath>
#include <map>

#include "edu_summary.hpp"

extern "C" {
#include "ambe2.h"
#include "ambe2_tables.h"
}

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

namespace {

// np.linspace(0, n - 1, count, dtype=int): the points are i * step, the last one exactly n - 1, truncated
std::size_t linspace_index(std::size_t i, std::size_t count, std::size_t n) {
    if (count == 1) return 0;
    if (i + 1 == count) return n - 1;
    const double step = static_cast<double>(n - 1) / static_cast<double>(count - 1);
    return static_cast<std::size_t>(static_cast<double>(i) * step);
}

constexpr int kUWidths[4] = {12, 12, 11, 14};

int popcount(std::uint32_t v) { int n = 0; for (; v; v &= v - 1) ++n; return n; }

// dibit36_to_c: the S28 Annex H de-interleave of the 72 bits of one block into c0..c3
void deinterleave(const std::string& nine, std::uint32_t c[4]) {
    c[0] = c[1] = c[2] = c[3] = 0;
    for (int s = 0; s < 36; ++s)
        for (int k = 0; k < 2; ++k) {
            const int bit_index = 2 * s + k;
            const int value = (static_cast<unsigned char>(nine[static_cast<std::size_t>(bit_index >> 3)]) >> (7 - (bit_index & 7))) & 1;
            c[INTERLEAVE[s][k][0]] |= static_cast<std::uint32_t>(value) << INTERLEAVE[s][k][1];
        }
}

// T49_Q: t[j] -> p[Q[j]]
int t49_q(int j) { return j < 39 ? j / 3 + 18 * (j % 3) : 13 + (j - 39) / 2 + 18 * ((j - 39) % 2); }

bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get<std::string>().empty();
    return !v.empty();
}

}  // namespace

FecReport fec_hard(const std::string& nine) {
    FecReport out;
    int e0 = 0, e1 = 0, failure = 0;
    if (nine.size() != 9 || ambe2_fec(reinterpret_cast<const std::uint8_t*>(nine.data()), 9, AMBE2_DIBIT36, out.u, &e0, &e1, &failure) != AMBE2_OK) return out;
    out.e0 = e0; out.e1 = e1; out.failure = failure != 0; out.ok = true;
    return out;
}

std::optional<FecReport> fec_soft(const std::string& hard, const std::string& soft) {
    const FecReport s = fec_hard(soft);
    if (!s.ok || s.e0 || s.e1) return std::nullopt;
    std::uint32_t ch[4], cs[4];
    deinterleave(hard, ch);
    deinterleave(soft, cs);
    if (cs[2] != ch[2] || cs[3] != ch[3]) return std::nullopt;
    FecReport out = s;
    const int d0 = popcount(ch[0] ^ cs[0]), d1 = popcount(ch[1] ^ cs[1]);
    out.e0 = std::min(d0, 4); out.e1 = std::min(d1, 3); out.failure = out.e0 == 4;
    return out;
}

bool fec_bad(const FecReport& r) { return r.failure || r.e0 >= 4 || (r.e0 >= 2 && r.e0 + r.e1 >= 6); }

std::string clean_bits(const FecReport (&reports)[4]) {
    std::string out;
    for (const auto& r : reports) {
        std::uint8_t p[49];
        int pos = 0;
        for (int w = 0; w < 4; ++w) for (int k = 0; k < kUWidths[w]; ++k) p[pos++] = static_cast<std::uint8_t>((r.u[w] >> (kUWidths[w] - 1 - k)) & 1);
        for (int j = 0; j < 49; ++j) out.push_back(static_cast<char>(p[t49_q(j)]));
    }
    return out;
}

RecordingEvidence::RecordingEvidence(std::vector<std::string> frames, std::vector<json> rows, long long malformed) : frames_(std::move(frames)), rows_(std::move(rows)) {
    aligned_ = !malformed && rows_.size() == frames_.size() && !frames_.empty();
    cursor_ = frames_.size();
}

FecReport RecordingEvidence::report(std::size_t index, std::size_t block) {
    const auto key = std::make_pair(index, block);
    const auto found = fec_.find(key);
    if (found != fec_.end()) return found->second;
    const std::string raw = frames_[index].substr(block * 9, 9);
    FecReport report = fec_hard(raw);
    if (aligned_) {
        const json& row = rows_[index];
        const auto soft_it = row.find("soft_fec");
        if (soft_it != row.end() && truthy(*soft_it) && soft_it->is_object()) {
            const auto blocks = soft_it->find("blocks");
            if (blocks != soft_it->end() && blocks->is_string()) {
                const std::string hex = blocks->get<std::string>();
                bool valid = hex.size() == 72;
                std::string soft;
                for (std::size_t i = 0; valid && i + 1 < hex.size(); i += 2) {
                    auto digit = [](char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; };
                    const int a = digit(hex[i]), b = digit(hex[i + 1]);
                    if (a < 0 || b < 0) valid = false; else soft.push_back(static_cast<char>(a * 16 + b));
                }
                if (valid && soft.size() == 36) { const auto s = fec_soft(raw, soft.substr(block * 9, 9)); if (s) report = *s; }
            }
        }
    }
    return fec_[key] = report;
}

namespace {
// allocation(row): the four blocks' roles from the RICH mode; unknown unless the parity is true
std::vector<std::string> allocation(const json& row) {
    const auto rich_it = row.find("rich");
    const json empty = json::object();
    const json& rich = rich_it != row.end() && truthy(*rich_it) && rich_it->is_object() ? *rich_it : empty;
    const auto parity = rich.find("parityOK"), mode = rich.find("M");
    if (parity == rich.end() || !parity->is_boolean() || !parity->get<bool>() || mode == rich.end() || !mode->is_number_integer()) return {"unknown", "unknown", "unknown", "unknown"};
    const long long m = mode->get<long long>();
    if (m < 0 || m > 4) return {"unknown", "unknown", "unknown", "unknown"};
    std::vector<std::string> out;
    for (int block = 0; block < 4; ++block) out.push_back((block < 2 ? (m == 2 || m == 3) : (m == 1 || m == 3)) ? "voice" : "nonvoice");
    return out;
}
}  // namespace

bool RecordingEvidence::scan(std::size_t count) {
    const std::size_t target = cursor_ > count ? cursor_ - count : 0;
    bool any = false;
    while (cursor_ > target) {
        any = true;
        const std::size_t index = cursor_ - 1;
        const std::string& burst = frames_[index];
        if (burst.size() == 36) {
            FecReport reports[4];
            for (std::size_t block = 0; block < 4; ++block) reports[block] = report(index, block);
            const auto roles = aligned_ ? allocation(rows_[index]) : std::vector<std::string>{"unknown", "unknown", "unknown", "unknown"};
            const bool voice = std::all_of(roles.begin(), roles.end(), [](const std::string& r) { return r == "voice"; });
            if (voice && std::none_of(std::begin(reports), std::end(reports), [](const FecReport& r) { return fec_bad(r); })) bits_[index] = clean_bits(reports);
        }
        scanned_.insert(index);
        cursor_ = index;
    }
    return any;
}

std::vector<VoiceRun> RecordingEvidence::runs() const {
    std::vector<VoiceRun> runs;
    std::vector<std::size_t> indices;
    auto flush = [&] {
        VoiceRun run;
        run.start = indices.front();
        run.stop = indices.back() + 1;
        for (const std::size_t i : indices) run.bits.push_back(bits_.at(i));
        runs.push_back(std::move(run));
        indices.clear();
    };
    for (const std::size_t index : scanned_) {   // std::set: ascending, as sorted(scanned)
        bool gap = indices.empty() || index != indices.back() + 1;
        if (aligned_ && !gap) {
            const auto m = rows_[index].find("missed");
            gap = m == rows_[index].end() || !m->is_number_integer() || m->get<long long>() != 0;
        } else if (!aligned_ && !gap) {
            gap = true;   // row = {} : type(row.get("missed")) is not int
        }
        if (indices.empty()) gap = true;
        if ((gap || !bits_.count(index)) && !indices.empty()) flush();
        if (bits_.count(index)) indices.push_back(index);
    }
    if (!indices.empty()) flush();
    return runs;
}

std::vector<std::string> RecordingEvidence::blocks(std::size_t limit) const {
    const auto all = runs();
    std::vector<std::string> blocks;
    for (auto run = all.rbegin(); run != all.rend(); ++run) {
        std::size_t end = run->bits.size();
        while (end >= 5) {
            std::string block;
            for (std::size_t i = end - 5; i < end; ++i) block += run->bits[i];
            blocks.push_back(std::move(block));
            end -= 5;
        }
    }
    if (blocks.size() < 2) {
        if (std::none_of(all.begin(), all.end(), [](const VoiceRun& r) { return r.bits.size() >= 4; })) return {};
        std::vector<std::string> out;
        for (auto run = all.rbegin(); run != all.rend(); ++run) { std::string joined; for (const auto& b : run->bits) joined += b; out.push_back(std::move(joined)); }
        return out;
    }
    if (blocks.size() > limit) {   // separate windows across the inspected audio: np.linspace(0, n - 1, limit, dtype=int)
        std::vector<std::string> picked;
        for (std::size_t i = 0; i < limit; ++i) picked.push_back(blocks[linspace_index(i, limit, blocks.size())]);
        return picked;
    }
    return blocks;
}

FramesView RecordingEvidence::verification_frames(std::size_t limit) const {
    FramesView result;
    const auto all = runs();
    std::vector<std::pair<std::size_t, std::size_t>> windows;
    for (auto run = all.rbegin(); run != all.rend(); ++run) {
        std::size_t stop = run->stop;
        while (stop > run->start) {
            const std::size_t start = std::max(run->start, stop >= run->start + 16 ? stop - 16 : run->start);
            windows.emplace_back(start, stop);
            stop = start;
        }
    }
    std::size_t total = 0;
    for (const auto& w : windows) total += w.second - w.first;
    if (total > limit && !windows.empty()) {
        const std::size_t count = std::min<std::size_t>(4, windows.size());
        std::vector<std::size_t> selected;
        for (std::size_t i = 0; i < count; ++i) selected.push_back(linspace_index(i, count, windows.size()));
        for (std::size_t i = 0; i < windows.size(); ++i) if (std::find(selected.begin(), selected.end(), i) == selected.end()) selected.push_back(i);
        std::vector<std::pair<std::size_t, std::size_t>> reordered;
        for (const std::size_t i : selected) reordered.push_back(windows[i]);
        windows = std::move(reordered);
    }
    for (const auto& [start, stop] : windows) {
        const std::size_t count = std::min(stop - start, limit - result.frames.size());
        if (limit <= result.frames.size() || count == 0) break;
        result.boundaries.insert(result.frames.size());
        for (std::size_t i = stop - count; i < stop; ++i) result.frames.push_back(frames_[i]);
    }
    return result;
}

Metrics RecordingEvidence::metrics() const {
    Metrics m;
    m.scanned = scanned_.size(); m.total = frames_.size(); m.aligned = aligned_; m.complete = complete();
    m.good_bursts80 = bits_.size();
    for (const auto& run : runs()) { m.longest_run80 = std::max(m.longest_run80, run.bits.size()); m.model_blocks += run.bits.size() / 5; }
    for (const std::size_t index : scanned_) {
        const auto roles = aligned_ ? allocation(rows_[index]) : std::vector<std::string>{"unknown", "unknown", "unknown", "unknown"};
        for (std::size_t block = 0; block < 4; ++block) {
            if (roles[block] != "voice") continue;
            ++m.voice_frames20;
            const auto found = fec_.find({index, block});
            if (found != fec_.end() && !fec_bad(found->second)) ++m.good_frames20;
        }
    }
    return m;
}

}  // namespace keytool
}  // namespace t98
