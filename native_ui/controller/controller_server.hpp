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
// The window's connection to the controller (the C++ twin of core.ui.controller.ControllerServer): a loopback TCP server on an ephemeral
// port; each client authenticates with the controller's token in its first packet, then receives the status (kind 1) and the display
// snapshot (kind 2) whenever they change and sends JSON requests (kind 1). Packets are a little-endian 32-bit length (kind byte + body)
// then the body, at most 2 MiB. The owner loop (run) applies the requests and polls the controller.
#pragma once
#include <atomic>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "controller_app.hpp"

namespace t98 {

class ControllerServer {
public:
    explicit ControllerServer(Controller& controller);
    ~ControllerServer();
    int port() const { return port_; }
    // Serves clients and runs the owner loop on this thread until the controller closes or stop() is called, then closes the controller.
    void run();
    void stop() { stopping_ = true; }

private:
    void accept_loop();
    void client_loop(std::uintptr_t socket);
    void enqueue(nlohmann::json request);

    Controller& controller_;
    std::uintptr_t listener_ = ~static_cast<std::uintptr_t>(0);
    int port_ = 0;
    std::atomic<bool> stopping_{false};
    std::mutex mutex_;
    std::deque<nlohmann::json> commands_;
    std::mutex clients_mutex_;
    std::vector<std::thread> clients_;
    std::atomic<int> live_clients_{0};
};

}  // namespace t98
