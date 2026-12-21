/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// RecordingWorker: the recording of calls on its own thread behind a bounded queue (core/audio/recordings.py RecordingWorker), so that disk writes never hold the decoder.
#pragma once
#include <condition_variable>
#include <deque>
#include <functional>
#include <mutex>
#include <thread>

#include "recording_manager.hpp"

namespace t98 {
namespace audio {

class RecordingThread {
public:
    explicit RecordingThread(std::function<void(const std::string&)> on_error = {});
    ~RecordingThread();
    // false (the item is dropped) when 1000 are already waiting
    bool submit(RecordingItem item);
    void set_ralcwi_models(RalcwiModels* models) { manager_.set_ralcwi_models(models); }   // before the first item
    // RecordingWorker.note_key (false: the queue is full, the notice is dropped)
    bool note_key(int channel, long long session_id, long long key);
    void stop();   // writes what is queued, closes the open calls
    std::size_t dropped() const { return dropped_; }

private:
    void run();
    std::mutex mutex_;
    std::condition_variable wake_;
    std::deque<RecordingItem> queue_;
    bool stopping_ = false;
    std::size_t dropped_ = 0;
    std::function<void(const std::string&)> on_error_;
    RecordingManager manager_;
    std::thread thread_;
};

}  // namespace audio
}  // namespace t98
