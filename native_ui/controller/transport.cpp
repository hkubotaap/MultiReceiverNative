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
#include "transport.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>

#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>

#pragma comment(lib, "ws2_32.lib")

namespace t98 {

namespace {

void ensure_winsock() {
    static const bool started = [] { WSADATA data; return WSAStartup(MAKEWORD(2, 2), &data) == 0; }();
    (void)started;
}

SOCKET listen_on(const std::string& endpoint, int backlog, unsigned short& bound_port, std::string* error) {
    ensure_winsock();
    std::string host;
    unsigned short port = 0;
    if (!parse_endpoint(endpoint, host, port)) {
        if (error) *error = "bad endpoint: " + endpoint;
        return INVALID_SOCKET;
    }
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) { if (error) *error = "socket failed"; return s; }
    const BOOL exclusive = TRUE;   // SO_EXCLUSIVEADDRUSE: a second process cannot share the port
    setsockopt(s, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive), sizeof exclusive);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    if (inet_pton(AF_INET, host.c_str(), &address.sin_addr) != 1) { closesocket(s); if (error) *error = "bad host: " + host; return INVALID_SOCKET; }
    if (bind(s, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0 || listen(s, backlog) != 0) {
        if (error) *error = "IPC port " + host + ":" + std::to_string(port) + " is already in use by another process";
        closesocket(s);
        return INVALID_SOCKET;
    }
    u_long nonblocking = 1;
    ioctlsocket(s, FIONBIO, &nonblocking);
    sockaddr_in actual{};
    int size = sizeof actual;
    getsockname(s, reinterpret_cast<sockaddr*>(&actual), &size);
    bound_port = ntohs(actual.sin_port);
    return s;
}

bool would_block() { return WSAGetLastError() == WSAEWOULDBLOCK; }

}  // namespace

bool parse_endpoint(const std::string& text, std::string& host, unsigned short& port) {
    auto digits = [](const std::string& s) { return !s.empty() && s.size() <= 5 && std::all_of(s.begin(), s.end(), [](unsigned char c) { return std::isdigit(c) != 0; }); };
    const auto colon = text.rfind(':');
    if (colon != std::string::npos && digits(text.substr(colon + 1))) {
        host = colon == 0 ? "127.0.0.1" : text.substr(0, colon);
        port = static_cast<unsigned short>(std::atoi(text.c_str() + colon + 1));
        return true;
    }
    if (digits(text)) { host = "127.0.0.1"; port = static_cast<unsigned short>(std::atoi(text.c_str())); return true; }
    return false;
}

// ----------------------------------------------------------------------------------------------- MessageReceiver
struct MessageReceiver::Impl {
    SOCKET listener = INVALID_SOCKET;
    std::map<SOCKET, std::string> clients;   // socket -> bytes not yet a whole message
    std::deque<std::string> ready;

    void drop(SOCKET s) { closesocket(s); clients.erase(s); }

    void accept_pending() {
        for (;;) {
            SOCKET c = accept(listener, nullptr, nullptr);
            if (c == INVALID_SOCKET) return;
            u_long nonblocking = 1;
            ioctlsocket(c, FIONBIO, &nonblocking);
            clients[c];
        }
    }

    void drain(SOCKET s) {
        char chunk[65536];
        const int n = ::recv(s, chunk, sizeof chunk, 0);
        if (n < 0) { if (!would_block()) drop(s); return; }
        if (n == 0) { drop(s); return; }
        std::string& buffer = clients[s];
        buffer.append(chunk, static_cast<std::size_t>(n));
        std::size_t at = 0;
        for (;;) {
            if (buffer.size() - at < 4) break;
            const auto* p = reinterpret_cast<const unsigned char*>(buffer.data()) + at;
            const std::size_t length = (static_cast<std::size_t>(p[0]) << 24) | (p[1] << 16) | (p[2] << 8) | p[3];
            if (length > kMaxMessageBytes) { drop(s); return; }
            if (buffer.size() - at < 4 + length) break;
            ready.emplace_back(buffer, at + 4, length);
            at += 4 + length;
        }
        buffer.erase(0, at);
    }
};

std::unique_ptr<MessageReceiver> MessageReceiver::open(const std::string& endpoint, std::string* error) {
    std::unique_ptr<MessageReceiver> receiver(new MessageReceiver);
    receiver->impl_.reset(new Impl);
    receiver->impl_->listener = listen_on(endpoint, 8, receiver->port_, error);
    if (receiver->impl_->listener == INVALID_SOCKET) return nullptr;
    return receiver;
}

MessageReceiver::~MessageReceiver() { close(); }

std::size_t MessageReceiver::client_count() const { return impl_ ? impl_->clients.size() : 0; }

std::optional<std::string> MessageReceiver::recv(int timeout_ms) {
    auto pop = [&]() -> std::optional<std::string> {
        if (impl_->ready.empty()) return std::nullopt;
        std::string message = std::move(impl_->ready.front());
        impl_->ready.pop_front();
        return message;
    };
    if (!impl_ || impl_->listener == INVALID_SOCKET) return std::nullopt;
    if (auto message = pop()) return message;
    const DWORD start = GetTickCount();
    for (;;) {
        fd_set readable;
        FD_ZERO(&readable);
        FD_SET(impl_->listener, &readable);
        for (const auto& entry : impl_->clients) FD_SET(entry.first, &readable);
        timeval wait{}, *wait_ptr = nullptr;
        if (timeout_ms >= 0) {
            const long remaining = std::max(0L, static_cast<long>(timeout_ms) - static_cast<long>(GetTickCount() - start));
            wait.tv_sec = remaining / 1000;
            wait.tv_usec = (remaining % 1000) * 1000;
            wait_ptr = &wait;
        }
        const int count = select(0, &readable, nullptr, nullptr, wait_ptr);
        if (count <= 0) return std::nullopt;
        if (FD_ISSET(impl_->listener, &readable)) impl_->accept_pending();
        std::vector<SOCKET> sockets;
        for (const auto& entry : impl_->clients) sockets.push_back(entry.first);
        for (SOCKET s : sockets)
            if (FD_ISSET(s, &readable)) impl_->drain(s);
        if (auto message = pop()) return message;
        if (timeout_ms >= 0 && static_cast<long>(GetTickCount() - start) >= timeout_ms) return std::nullopt;
    }
}

void MessageReceiver::close() {
    if (!impl_) return;
    for (const auto& entry : impl_->clients) closesocket(entry.first);
    impl_->clients.clear();
    if (impl_->listener != INVALID_SOCKET) closesocket(impl_->listener);
    impl_->listener = INVALID_SOCKET;
}

// -------------------------------------------------------------------------------------------------- PushServer
struct PushServer::Impl {
    SOCKET listener = INVALID_SOCKET, client = INVALID_SOCKET;
    std::string pending;

    void drop() { if (client != INVALID_SOCKET) closesocket(client); client = INVALID_SOCKET; pending.clear(); }

    bool accept_client() {
        if (client != INVALID_SOCKET) return true;
        SOCKET c = accept(listener, nullptr, nullptr);
        if (c == INVALID_SOCKET) return false;
        u_long nonblocking = 1;
        ioctlsocket(c, FIONBIO, &nonblocking);
        const BOOL nodelay = TRUE;
        setsockopt(c, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&nodelay), sizeof nodelay);
        client = c;
        pending.clear();
        return true;
    }

    bool flush() {
        while (!pending.empty()) {
            const int n = ::send(client, pending.data(), static_cast<int>(std::min<std::size_t>(pending.size(), 1 << 20)), 0);
            if (n < 0) { if (would_block()) return true; drop(); return false; }
            if (n == 0) { drop(); return false; }
            pending.erase(0, static_cast<std::size_t>(n));
        }
        return true;
    }
};

std::unique_ptr<PushServer> PushServer::open(const std::string& endpoint, std::string* error) {
    std::unique_ptr<PushServer> server(new PushServer);
    server->impl_.reset(new Impl);
    server->impl_->listener = listen_on(endpoint, 1, server->port_, error);
    if (server->impl_->listener == INVALID_SOCKET) return nullptr;
    return server;
}

PushServer::~PushServer() { close(); }

bool PushServer::has_client() const { return impl_ && impl_->client != INVALID_SOCKET; }

bool PushServer::send(const std::string& payload) {
    if (!impl_ || !impl_->accept_client()) return false;
    if (payload.size() > kMaxMessageBytes) return false;
    const std::uint32_t length = static_cast<std::uint32_t>(payload.size());
    const char prefix[4] = {static_cast<char>(length >> 24), static_cast<char>(length >> 16), static_cast<char>(length >> 8), static_cast<char>(length)};
    impl_->pending.append(prefix, 4);
    impl_->pending += payload;
    if (impl_->pending.size() > kMaxSendBacklog) { impl_->drop(); return false; }
    return impl_->flush();
}

void PushServer::close() {
    if (!impl_) return;
    impl_->drop();
    if (impl_->listener != INVALID_SOCKET) closesocket(impl_->listener);
    impl_->listener = INVALID_SOCKET;
}

}  // namespace t98
