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
#include <atomic>
#include <condition_variable>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include "json.hpp"

namespace t98::web {
class AudioServer {
public:
    AudioServer(const std::string& host, int port, const std::string& password, const std::string& recordings);
    ~AudioServer();
    AudioServer(const AudioServer&) = delete;
    AudioServer& operator=(const AudioServer&) = delete;
    int port() const { return port_; }
    int pcm_port() const { return pcm_port_; }
    const std::string& pcm_key() const { return pcm_key_; }
    void status(nlohmann::json value);
    bool source_active();
private:
    void accept_loop();
    void pcm_loop();
    void serve(std::uintptr_t socket, const std::string& peer);
    nlohmann::json recordings();
    struct File { std::string path, relative; std::uint64_t size; std::int64_t stamp; };
    std::uintptr_t listener_ = ~std::uintptr_t(0), pcm_ = ~std::uintptr_t(0);
    std::uintptr_t directory_change_ = ~std::uintptr_t(0);
    int port_ = 0, pcm_port_ = 0;
    std::string password_, root_, pcm_key_;
    std::atomic<bool> stopping_{false};
    std::thread accept_thread_, pcm_thread_;
    struct Worker { std::thread thread; std::shared_ptr<std::atomic<bool>> done; };
    std::vector<Worker> workers_;
    std::mutex mutex_;
    std::condition_variable changed_;
    struct Chunk { std::uint64_t sequence; std::string pcm; };
    std::deque<Chunk> chunks_;
    std::uint64_t sequence_ = 0, pcm_bytes_ = 0;
    double last_feed_ = -100;
    nlohmann::json status_ = {{"state", "starting"}, {"error", ""}};
    std::map<std::string, double> sessions_;
    std::map<std::string, std::pair<int, double>> failures_;
    std::map<std::string, File> files_;
    std::mutex scan_mutex_;
    double scanned_at_ = -100;
    std::uint64_t revision_ = 0;
    nlohmann::json catalog_ = nlohmann::json::array();
};
}
