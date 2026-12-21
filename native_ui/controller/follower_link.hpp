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
// The Python follower (stage 4): the Python Controller running beside the C++ one for the features that are not ported yet. The C++ controller
// starts it (app/tools/native_controller.py), connects to it like a window does (token handshake, status / snapshot / eye packets), relays every
// request to it, and takes the status keys of the unported features from it. Stack-owning requests stay with the C++ controller.
#pragma once
#include <atomic>
#include <condition_variable>
#include <deque>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"

namespace t98 {

// What the controller needs of the follower. The production one is FollowerLink; tests use a scripted fake.
class FollowerPort {
public:
    virtual ~FollowerPort() = default;
    // relays a request; returns its serial (the follower echoes the newest handled serial as "serial_ack" in its status)
    virtual long send(nlohmann::json request) = 0;
    // the newest status the follower published (none before the first)
    virtual std::optional<nlohmann::json> status() = 0;
    // how many statuses arrived so far (to notice a change cheaply)
    virtual long status_count() = 0;
    // a running stack's data for the follower: a raw status packet of a service (droppable under load), the process chips as a JSON list
    virtual void feed_packet(const std::string& raw) = 0;
    virtual void feed_processes(const nlohmann::json& views) = 0;
    // what the follower asked the stack's owner to do (calls), and the eye-pattern bodies it produced (for the window)
    virtual std::vector<nlohmann::json> take_calls() = 0;
    virtual std::vector<std::string> take_eye_packets() = 0;
};

struct FollowerOptions {
    std::wstring python;               // the interpreter of the distribution
    std::wstring app_root;             // the folder of native_controller.py
    std::string ready_file;            // where the follower writes its session (host, port, token, pid)
    unsigned long parent_pid = 0;      // the follower ends with this process
    std::wstring library_path;         // python\Library\bin, put first on PATH ("" = none)
};

class FollowerLink : public FollowerPort {
public:
    explicit FollowerLink(FollowerOptions options);
    ~FollowerLink() override;
    bool start(std::string* error);    // spawns the follower; connecting happens in the background
    long send(nlohmann::json request) override;
    std::optional<nlohmann::json> status() override;
    long status_count() override { return status_count_; }
    void feed_packet(const std::string& raw) override;
    void feed_processes(const nlohmann::json& views) override;
    std::vector<nlohmann::json> take_calls() override;
    std::vector<std::string> take_eye_packets() override;
    bool connected() const { return connected_; }
    std::string last_error();
    void stop();

private:
    void run();
    void sender();
    void enqueue(std::string bytes, bool droppable);
    FollowerOptions options_;
    struct Impl;
    std::unique_ptr<Impl> impl_;
    std::thread worker_;
    std::atomic<bool> stopping_{false}, connected_{false};
    std::atomic<long> serial_{0}, status_count_{0};
    std::mutex mutex_;
    std::optional<nlohmann::json> status_;
    struct Outgoing { std::string bytes; bool droppable; };
    std::deque<Outgoing> outgoing_;     // everything for the follower, in order; a backlog drops the oldest droppable packets
    std::size_t outgoing_bytes_ = 0;
    std::condition_variable wake_;
    std::thread sender_;
    std::deque<nlohmann::json> calls_;
    std::deque<std::string> eye_;
    std::string error_;
};

}  // namespace t98
