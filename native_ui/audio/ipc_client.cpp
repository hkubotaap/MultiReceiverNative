/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ipc_client.hpp"

#include <ws2tcpip.h>

extern "C" {
#include "ipc_tcp.h"
}

namespace t98 {
namespace audio {

IpcClient::~IpcClient() { close(); }

void IpcClient::close() {
    if (socket_ != INVALID_SOCKET) closesocket(socket_);
    socket_ = INVALID_SOCKET;
}

bool IpcClient::connect(const std::string& endpoint, int retry_ms, int timeout_ms, std::string* error) {
    WSADATA data;
    WSAStartup(MAKEWORD(2, 2), &data);
    sockaddr_in address{};
    if (ipc_parse_endpoint(endpoint.c_str(), &address) != 0) { if (error) *error = "Invalid endpoint: " + endpoint; return false; }
    socket_ = ipc_connect(&address, retry_ms, timeout_ms);
    if (socket_ == INVALID_SOCKET) { if (error) *error = "Could not connect to " + endpoint; return false; }
    ipc_nonblocking(socket_);
    closed_ = false;
    pending_.clear();
    return true;
}

bool IpcClient::try_recv(std::string& message) {
    if (socket_ == INVALID_SOCKET) return false;
    char buffer[65536];
    while (true) {   // take what the socket has
        const int n = recv(socket_, buffer, sizeof buffer, 0);
        if (n > 0) { pending_.append(buffer, static_cast<std::size_t>(n)); continue; }
        if (n == 0) closed_ = true;
        else if (WSAGetLastError() != WSAEWOULDBLOCK) closed_ = true;
        break;
    }
    if (pending_.size() < 4) return false;
    const std::uint32_t size = (static_cast<std::uint32_t>(static_cast<unsigned char>(pending_[0])) << 24) | (static_cast<std::uint32_t>(static_cast<unsigned char>(pending_[1])) << 16) |
                               (static_cast<std::uint32_t>(static_cast<unsigned char>(pending_[2])) << 8) | static_cast<std::uint32_t>(static_cast<unsigned char>(pending_[3]));
    if (size > IPC_MAX_MESSAGE) { closed_ = true; return false; }
    if (pending_.size() < 4 + static_cast<std::size_t>(size)) return false;
    message.assign(pending_, 4, size);
    pending_.erase(0, 4 + static_cast<std::size_t>(size));
    return true;
}

bool IpcClient::send(const std::string& message) {
    if (socket_ == INVALID_SOCKET) return false;
    std::string framed;
    const std::uint32_t size = static_cast<std::uint32_t>(message.size());
    framed.push_back(static_cast<char>(size >> 24)); framed.push_back(static_cast<char>(size >> 16)); framed.push_back(static_cast<char>(size >> 8)); framed.push_back(static_cast<char>(size));
    framed += message;
    std::size_t sent = 0;
    while (sent < framed.size()) {
        const int n = ::send(socket_, framed.data() + sent, static_cast<int>(framed.size() - sent), 0);
        if (n > 0) { sent += static_cast<std::size_t>(n); continue; }
        if (WSAGetLastError() == WSAEWOULDBLOCK) { Sleep(1); continue; }
        closed_ = true;
        return false;
    }
    return true;
}

int wait_readable(IpcClient* const* clients, int count, int timeout_ms) {
    fd_set readable;
    FD_ZERO(&readable);
    int registered = 0;
    for (int i = 0; i < count; ++i) if (clients[i] && clients[i]->connected()) { FD_SET(clients[i]->handle(), &readable); ++registered; }
    if (!registered) { Sleep(static_cast<DWORD>(timeout_ms)); return 0; }
    timeval timeout{timeout_ms / 1000, (timeout_ms % 1000) * 1000};
    const int ready = select(0, &readable, nullptr, nullptr, &timeout);
    return ready > 0 ? ready : 0;
}

}  // namespace audio
}  // namespace t98
