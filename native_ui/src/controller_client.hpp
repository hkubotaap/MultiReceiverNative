/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include "json.hpp"
#include <atomic>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace t98 {
// All network I/O runs on one worker; the render thread only copies latest state.
class ControllerClient {
public:
    ControllerClient(std::string endpoint,std::string token);
    ~ControllerClient();
    ControllerClient(const ControllerClient&)=delete;
    ControllerClient& operator=(const ControllerClient&)=delete;
    void command(nlohmann::json value);
    nlohmann::json status();
    // Copies the status into ``out`` only when it changed since ``seen``; the status can hold hundreds of
    // 利用監視 rows, too much to copy on every frame.
    bool status_if_changed(nlohmann::json& out,std::uint64_t& seen);
    std::vector<uint8_t> snapshot();
    // アイパターン packets (kind 3) since the last call, oldest first; every one counts (calls and new eyes).
    std::vector<std::vector<uint8_t>> eye_packets();
private:
    void run(std::string endpoint,std::string token);
    std::atomic<bool> stop_{false};
    std::mutex mutex_;
    nlohmann::json status_={{"state","connecting"},{"mock",false}};
    std::uint64_t status_version_=1;   // bumped on every change of status_
    std::vector<uint8_t> snapshot_;
    std::deque<std::vector<uint8_t>> eye_packets_;
    std::deque<std::string> commands_;
    std::thread worker_;
};
}
