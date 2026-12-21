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
#include "key_job.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <ctime>
#include <filesystem>

#include "edu_summary.hpp"
#include "key_cache.hpp"
#include "offline_render.hpp"
#include "recording_files.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

std::optional<double> recording_time(const std::string& base) {
    if (base.size() < 22 || base[8] != '_' || base[15] != '_') return std::nullopt;
    for (std::size_t i = 0; i < 22; ++i) if (i != 8 && i != 15 && (base[i] < '0' || base[i] > '9')) return std::nullopt;
    std::tm tm{};
    tm.tm_year = std::stoi(base.substr(0, 4)) - 1900; tm.tm_mon = std::stoi(base.substr(4, 2)) - 1; tm.tm_mday = std::stoi(base.substr(6, 2));
    tm.tm_hour = std::stoi(base.substr(9, 2)); tm.tm_min = std::stoi(base.substr(11, 2)); tm.tm_sec = std::stoi(base.substr(13, 2)); tm.tm_isdst = -1;
    const std::time_t t = std::mktime(&tm);
    return t == static_cast<std::time_t>(-1) ? std::nullopt : std::optional<double>(static_cast<double>(t) + std::stod(base.substr(16, 6)) / 1e6);
}

KeyJob::KeyJob(std::string data_dir, std::string app_root) : data_dir_(std::move(data_dir)), app_root_(std::move(app_root)) {}

KeyJob::~KeyJob() { latest_ = ~0ULL; if (thread_.joinable()) thread_.join(); }

KeyJob::State KeyJob::state() const { std::lock_guard<std::mutex> g(lock_); return state_; }

void KeyJob::cancel() { std::lock_guard<std::mutex> g(lock_); ++latest_; state_.running = false; }

void KeyJob::start(const std::string& path) {
    std::uint64_t generation;
    {
        std::lock_guard<std::mutex> g(lock_);
        generation = ++latest_;
        state_ = State{};
        state_.generation = generation;
        state_.path = path;
        state_.running = true;
        state_.message = "鍵を探索中… 初回はモデルの準備に時間がかかります。";
    }
    if (thread_.joinable()) thread_.join();
    thread_ = std::thread([this, generation, path] { work(generation, path); });
}

std::shared_ptr<SeriesSearch> KeyJob::series() {
    if (!series_) {
        namespace fsx = std::filesystem;
        const char* override_dll = nullptr;
        (void)override_dll;
        const fsx::path root = fsx::path(P(app_root_)).parent_path();
        const fsx::path dll = root / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll";
        const fsx::path model = fsx::path(P(app_root_)) / "models" / "secret_voice" / "ambe2_hybrid.onnx";
        for (const fsx::path& needed : {dll, model}) if (!fsx::exists(needed)) throw std::runtime_error("鍵探索に必要なファイルがありません: " + needed.u8string());
        const unsigned cores = std::thread::hardware_concurrency();
        series_ = std::make_shared<SeriesSearch>(std::make_shared<secret::HybridModel>(dll.wstring(), model.wstring(), static_cast<int>(std::max(1u, (cores ? cores : 4) / 2))));
    }
    return series_;
}

namespace {

std::shared_ptr<RecordingEvidence> evidence_of(const std::string& raw_path, const std::string& edu) {
    RawRecording raw = read_raw(raw_path);
    if (!raw.error.empty()) throw std::runtime_error(raw.error);
    std::vector<json> rows;
    long long malformed = 0;
    if (!edu.empty()) { const auto loaded = load_edu_rows(edu); if (loaded) rows = *loaded; const auto summary = parse_summary(edu); if (summary) malformed = summary->malformed; }
    return std::make_shared<RecordingEvidence>(raw.frames, rows, malformed);
}

struct PoolEntry { std::string path; std::tuple<bool, long long, int, bool, double, long long, double, std::string> rank; };

}  // namespace

void KeyJob::work(std::uint64_t generation, std::string path) {
    auto current = [&] { return generation == latest_.load(); };
    auto finish = [&](auto&& update) { std::lock_guard<std::mutex> g(lock_); if (current()) { update(state_); state_.running = false; state_.finished = true; } };
    try {
        const Layout layout = layout_for(data_dir_);
        const HeaderInfo header = read_header_info(path);
        const std::string edu = edu_path(layout, recording_base(path));
        const auto target = evidence_of(path, edu);
        const auto summary = edu.empty() ? std::nullopt : parse_summary(edu);
        const std::optional<long long> uc = target->aligned() && summary && summary->uc ? summary->uc : std::nullopt;
        const auto stamp = file_stamp(path);
        const auto search_series = series();
        if (!current()) return;

        auto progress = [&](const std::string&, const std::string& message, long long done, long long total) {
            std::lock_guard<std::mutex> g(lock_);
            if (current()) state_.message = message + (total > 0 && done >= 0 ? "  " + std::to_string(done) + "/" + std::to_string(total) : "");
        };
        RecordingSearch search(*search_series, progress, [&] { return !current(); });

        // the nearby recordings of the same channel and user code, nearest in time first (RecordingIndex.pool_candidates, read lazily)
        std::vector<PoolEntry> pool;
        std::size_t next = 0, inspected = 0;
        bool listed = false;
        PoolSources provider = [&](std::string* out_path) -> std::shared_ptr<RecordingEvidence> {
            if (!listed) {
                listed = true;
                if (!header.ok || !header.freq_hz || !uc) return nullptr;
                const std::string needle = "_" + std::to_string(*header.freq_hz) + "_";
                const double reference = recording_time(recording_base(path)).value_or(0);
                std::vector<std::pair<double, std::string>> same_channel;
                for (const auto& f : list_files(layout.raw, ".t98raw")) {
                    if (file_name(f.path).find(needle) == std::string::npos || f.path == path) continue;
                    const auto when = recording_time(recording_base(f.path));
                    same_channel.emplace_back(std::fabs((when ? *when : 0.0) - reference), f.path);
                }
                std::sort(same_channel.begin(), same_channel.end());
                if (same_channel.size() > 200) same_channel.resize(200);   // the ranking is dominated by the distance in time: only the nearest ones can win
                for (const auto& [distance, candidate] : same_channel) {
                    if (!current()) return nullptr;
                    const HeaderInfo h = read_header_info(candidate);
                    if (!h.ok || h.freq_hz != header.freq_hz || !h.secret || !*h.secret) continue;
                    const std::string candidate_edu = edu_path(layout, recording_base(candidate));
                    if (candidate_edu.empty()) continue;
                    const auto s = parse_summary(candidate_edu);
                    if (!s || !s->uc || *s->uc != *uc) continue;
                    const bool incompatible = summary && summary->mk && *summary->mk != 0 && s->mk && *s->mk != 0 && *s->mk != *summary->mk;
                    const double loss = s->bursts + s->lost ? static_cast<double>(s->lost) / static_cast<double>(s->bursts + s->lost) : 1.0;
                    pool.push_back({candidate, {incompatible, static_cast<long long>(std::floor(distance / 900)), 1, !header.csm->empty() && h.csm != header.csm, loss, -std::min<long long>(s->voice, 100), distance, recording_base(candidate)}});
                }
                std::stable_sort(pool.begin(), pool.end(), [](const PoolEntry& a, const PoolEntry& b) { return a.rank < b.rank; });
            }
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(0);
            (void)deadline;
            while (next < pool.size()) {
                if (!current() || inspected >= 32) return nullptr;
                ++inspected;
                const std::string& candidate = pool[next++].path;
                try {
                    const auto entry = evidence_of(candidate, edu_path(layout, recording_base(candidate)));
                    const auto s = parse_summary(edu_path(layout, recording_base(candidate)));
                    if (!entry->aligned() || !s || !s->uc || *s->uc != *uc) continue;
                    *out_path = candidate;
                    return entry;
                } catch (const std::exception&) { continue; }
            }
            return nullptr;
        };

        const SearchOutcome outcome = search.run(*target, 0, false, true, false, uc, provider);
        bool remembered = false;
        if (outcome.key && *outcome.key && outcome.checked && header.ok) {
            RecordingKeyCache cache((fs::path(P(data_dir_)) / "recording_keys.json").u8string());
            remembered = cache.remember(path, header.freq_hz, uc, *outcome.key, stamp, RecordingKeyCache::context_for(edu, 0), edu);
        }
        finish([&](State& s) { s.key = outcome.key; s.message = outcome.reason; s.remembered = remembered; s.candidates = outcome.candidates; s.sources = outcome.sources; });
    } catch (const CancelledError&) {
    } catch (const std::exception& e) {
        finish([&](State& s) { s.error = e.what(); s.message = std::string("探索エラー: ") + e.what(); });
    }
}

}  // namespace keytool
}  // namespace t98
