/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// Finishing a closed secret call's WAV and EDU after its key arrives: core/audio/recording_repair.py (repair_key_waiting_wav, RecordingRepairWorker)
// and repair_execution.reference, on the C pieces of listening_dsp (source stamps, stage files, staged outputs with the job's checks, publication with
// a rollback). The RAW is never touched; every burst is decoded again with the key and its row says so ("key_restored").
#pragma once
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <functional>
#include <mutex>
#include <string>
#include <thread>

#include "json.hpp"

namespace t98 {
namespace audio {

struct RepairJob {
    std::filesystem::path raw, edu, wav;
    long long key = 0;
    nlohmann::ordered_json options = nlohmann::ordered_json::object();   // the settings the call was recorded with
};

// true: the WAV and EDU were replaced. false: no burst of the call had waited for its key, nothing changed.
// Throws std::runtime_error (std::invalid_argument for a bad key): the files stay as they were, except that a failed rollback leaves the original WAV in a backup, named in the message.
bool repair_key_waiting_wav(const RepairJob& job);

class RecordingRepairWorker {
public:
    // `repair`: what runs a job (default: repair_key_waiting_wav); `on_error`: a message for the user
    explicit RecordingRepairWorker(std::function<void(const std::string&)> on_error, std::function<bool(const RepairJob&)> repair = {});
    ~RecordingRepairWorker();
    void submit(const RepairJob& job);   // at most 128 wait; the thread starts with the first job
    void close();                        // finishes what is queued (up to 30 s)
    int completed() const;

private:
    void run();
    std::function<void(const std::string&)> on_error_;
    std::function<bool(const RepairJob&)> repair_;
    mutable std::mutex mutex_;
    std::condition_variable wake_;
    std::deque<RepairJob> queue_;
    std::thread thread_;
    bool closed_ = false, stopping_ = false;
    int completed_ = 0;
};

}  // namespace audio
}  // namespace t98
