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
// The key search of one recording for the window (KeyTool._search / _search_recording_bg): a worker thread loads the models once, collects the nearby recordings of the same channel and user
// code, runs RecordingSearch and, when a key is confirmed on the recording itself, remembers it in recording_keys.json. A newer request or cancel() ends the running one.
#pragma once
#include <atomic>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "recording_search.hpp"

namespace t98 {
namespace keytool {

std::optional<double> recording_time(const std::string& base);   // "YYYYMMDD_HHMMSS_ffffff" as local epoch seconds

class KeyJob {
public:
    struct State {
        std::uint64_t generation = 0;
        std::string path;
        bool running = false, finished = false;
        std::string message;                    // what it is doing / the reason of the outcome
        std::optional<std::uint32_t> key;       // the confirmed key (0 = plain) when finished
        bool remembered = false;
        std::string error;
        std::vector<VerifiedCandidate> candidates;   // the candidates of the search, the checked one first
        std::vector<std::string> sources;            // the nearby recordings that were used
    };
    KeyJob(std::string data_dir, std::string app_root);
    ~KeyJob();
    KeyJob(const KeyJob&) = delete;
    KeyJob& operator=(const KeyJob&) = delete;
    void start(const std::string& path);
    void cancel();
    State state() const;
private:
    void work(std::uint64_t generation, std::string path);
    std::shared_ptr<SeriesSearch> series();
    std::string data_dir_, app_root_;
    mutable std::mutex lock_;
    std::atomic<std::uint64_t> latest_{0};
    State state_;
    std::shared_ptr<SeriesSearch> series_;
    std::thread thread_;
};

}  // namespace keytool
}  // namespace t98
