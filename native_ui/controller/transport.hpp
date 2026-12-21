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
// The controller's loopback transport (the C++ twin of ipc/transport/_tcp.py, the Windows side of uds_seqpacket):
// TCP on 127.0.0.1 with a 4-byte big-endian length before every message. MessageReceiver is UdsSeqpacketReceiver (the
// services connect to it and send their status), PushServer is UdsSeqpacketServer (the one client, the RF backend, is sent
// control messages). Windows only (Winsock).
#pragma once
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace t98 {

constexpr std::size_t kMaxMessageBytes = 64u * 1024 * 1024;   // a larger length prefix drops the client
constexpr std::size_t kMaxSendBacklog = 8u * 1024 * 1024;     // unsent data beyond this drops the client

// "host:port", "port" or a bare number; false for anything else (the Python hashes a path-like text into a port,
// which the controller never uses: it passes the services explicit host:port endpoints)
bool parse_endpoint(const std::string& text, std::string& host, unsigned short& port);

class MessageReceiver {
public:
    // listens (exclusively: a port another process holds is an error, as the Python says) and returns nothing on failure
    static std::unique_ptr<MessageReceiver> open(const std::string& endpoint, std::string* error = nullptr);
    ~MessageReceiver();
    // the next complete message from any client; nothing after timeout_ms (negative = wait)
    std::optional<std::string> recv(int timeout_ms);
    std::size_t client_count() const;
    void close();
    unsigned short port() const { return port_; }

private:
    MessageReceiver() = default;
    struct Impl;
    std::unique_ptr<Impl> impl_;
    unsigned short port_ = 0;
};

class PushServer {
public:
    static std::unique_ptr<PushServer> open(const std::string& endpoint, std::string* error = nullptr);
    ~PushServer();
    // false when no client has connected, the send backlog is exceeded (the client is dropped) or the connection broke
    bool send(const std::string& payload);
    bool has_client() const;
    void close();
    unsigned short port() const { return port_; }

private:
    PushServer() = default;
    struct Impl;
    std::unique_ptr<Impl> impl_;
    unsigned short port_ = 0;
};

}  // namespace t98
