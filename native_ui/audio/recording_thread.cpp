/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_thread.hpp"

#include <chrono>

namespace t98 {
namespace audio {

namespace { constexpr std::size_t kQueueLimit = 1000; double wall() { using namespace std::chrono; return duration<double>(system_clock::now().time_since_epoch()).count(); } }

RecordingThread::RecordingThread(std::function<void(const std::string&)> on_error) : on_error_(std::move(on_error)), manager_({}, on_error_) { thread_ = std::thread([this] { run(); }); }
RecordingThread::~RecordingThread() { stop(); }

bool RecordingThread::submit(RecordingItem item) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (stopping_ || queue_.size() >= kQueueLimit) { ++dropped_; return false; }
        queue_.push_back(std::move(item));
    }
    wake_.notify_one();
    return true;
}

void RecordingThread::stop() {
    { std::lock_guard<std::mutex> lock(mutex_); if (stopping_) return; stopping_ = true; }
    wake_.notify_all();
    if (thread_.joinable()) thread_.join();
}

bool RecordingThread::note_key(int channel, long long session_id, long long key) {
    if (!key || !valid_secret_key(key)) return false;
    RecordingItem item;
    item.key_notice = true;
    item.packet.channel_id = static_cast<std::uint16_t>(channel);
    item.session_id = session_id;
    item.key = key;
    return submit(std::move(item));
}

void RecordingThread::run() {
    for (;;) {
        RecordingItem item;
        bool have = false;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_.wait_for(lock, std::chrono::milliseconds(500), [this] { return stopping_ || !queue_.empty(); });
            if (!queue_.empty()) { item = std::move(queue_.front()); queue_.pop_front(); have = true; }
            else if (stopping_) break;
        }
        try {
            if (have) manager_.handle(item); else manager_.expire(wall());
        } catch (const std::exception& e) { if (on_error_) on_error_(e.what()); }
    }
    try { manager_.close_all(); } catch (const std::exception& e) { if (on_error_) on_error_(e.what()); }
}

}  // namespace audio
}  // namespace t98
