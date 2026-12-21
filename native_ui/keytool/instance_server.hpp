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
// core/audio/tool_instance.InstanceServer in C++: how the receiver hands a recording to, or just shows, a recording tool that is already running. The tool listens on 127.0.0.1 (an ephemeral port)
// and writes the port, its pid and a random token to key_tool_instance.json in its data folder; a sender writes one JSON line {"token", "open": path} or {"token", "show": true} and waits for "ok".
#pragma once
#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace t98 {
namespace keytool {

struct InstanceRequest {
    std::optional<std::string> target;   // a recording to open; nullopt: just show the window
    void done();
    bool wait(int milliseconds);
private:
    std::mutex lock;
    std::condition_variable cv;
    bool handled = false;
};

class InstanceServer {
public:
    explicit InstanceServer(const std::string& data_dir);   // throws std::runtime_error when it cannot listen
    ~InstanceServer();
    InstanceServer(const InstanceServer&) = delete;
    InstanceServer& operator=(const InstanceServer&) = delete;
    // the pending requests; the GUI thread handles each and calls done()
    std::vector<std::shared_ptr<InstanceRequest>> take();
    int port() const { return port_; }
    const std::string& token() const { return token_; }
private:
    void serve();
    void handle(unsigned long long connection);
    std::string path_, token_;
    unsigned long long listener_ = ~0ULL;
    int port_ = 0;
    bool closed_ = false;
    std::mutex lock_;
    std::vector<std::shared_ptr<InstanceRequest>> requests_;
    std::thread thread_;
};

}  // namespace keytool
}  // namespace t98
