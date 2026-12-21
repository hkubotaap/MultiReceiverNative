/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The receiver's loopback IPC (ipc/transport/_tcp.py) from the reading side: TCP on 127.0.0.1, each message behind a 4-byte big-endian length.
// Connecting is ipc_tcp.c's (with retries); this adds the framed, non-blocking receive and the send of a whole message.
#pragma once
#include <string>

#include <winsock2.h>

namespace t98 {
namespace audio {

class IpcClient {
public:
    IpcClient() = default;
    ~IpcClient();
    IpcClient(const IpcClient&) = delete;
    IpcClient& operator=(const IpcClient&) = delete;
    // "host:port"; false (reason in *error) when it cannot connect within timeout_ms
    bool connect(const std::string& endpoint, int retry_ms, int timeout_ms, std::string* error);
    bool connected() const { return socket_ != INVALID_SOCKET; }
    SOCKET handle() const { return socket_; }
    // the next whole message, or false when none is complete yet (or the peer closed: closed() then says so)
    bool try_recv(std::string& message);
    bool closed() const { return closed_; }
    bool send(const std::string& message);   // framed; false when it could not be sent at once
    void close();

private:
    SOCKET socket_ = INVALID_SOCKET;
    std::string pending_;
    bool closed_ = false;
};

// waits until one of the clients has data (or timeout_ms passes); returns how many are readable
int wait_readable(IpcClient* const* clients, int count, int timeout_ms);

}  // namespace audio
}  // namespace t98
