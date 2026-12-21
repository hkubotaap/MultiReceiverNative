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
#include "controller_server.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <stdexcept>

namespace t98 {
using nlohmann::json;

namespace {

constexpr std::size_t kMaxPacket = 2 * 1024 * 1024;
constexpr std::size_t kMaxQueued = 64;

struct WinsockInit {
    WinsockInit() { WSADATA data; WSAStartup(MAKEWORD(2, 2), &data); }
    ~WinsockInit() { WSACleanup(); }
};

// reads exactly `size` bytes; false on close or error; honours `stop` between 200 ms waits
bool read_exact(SOCKET s, std::string& out, std::size_t size, const std::atomic<bool>& stop, bool* timed_out_idle = nullptr) {
    out.clear();
    while (out.size() < size) {
        fd_set read;
        FD_ZERO(&read);
        FD_SET(s, &read);
        timeval wait{0, 20000};
        const int ready = select(0, &read, nullptr, nullptr, &wait);
        if (ready < 0) return false;
        if (ready == 0) {
            if (stop) return false;
            if (timed_out_idle && out.empty()) { *timed_out_idle = true; return false; }
            continue;
        }
        char buffer[65536];
        const int n = recv(s, buffer, static_cast<int>(std::min<std::size_t>(sizeof buffer, size - out.size())), 0);
        if (n <= 0) return false;
        out.append(buffer, static_cast<std::size_t>(n));
    }
    return true;
}

bool send_all(SOCKET s, const std::string& data) {
    std::size_t sent = 0;
    while (sent < data.size()) {
        fd_set write;
        FD_ZERO(&write);
        FD_SET(s, &write);
        timeval wait{3, 0};
        if (select(0, nullptr, &write, nullptr, &wait) <= 0) return false;
        const int n = send(s, data.data() + sent, static_cast<int>(std::min<std::size_t>(data.size() - sent, 1 << 20)), 0);
        if (n <= 0) return false;
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

bool constant_time_equal(const std::string& a, const std::string& b) {
    unsigned char diff = static_cast<unsigned char>(a.size() != b.size());
    for (std::size_t i = 0; i < std::min(a.size(), b.size()); ++i) diff |= static_cast<unsigned char>(a[i] ^ b[i]);
    return diff == 0;
}

}  // namespace

ControllerServer::ControllerServer(Controller& controller) : controller_(controller) {
    static WinsockInit winsock;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) throw std::runtime_error("cannot create the controller socket");
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = 0;
    if (bind(s, reinterpret_cast<sockaddr*>(&address), sizeof address) == SOCKET_ERROR || listen(s, 4) == SOCKET_ERROR) {
        closesocket(s);
        throw std::runtime_error("cannot listen on the controller socket");
    }
    int length = sizeof address;
    getsockname(s, reinterpret_cast<sockaddr*>(&address), &length);
    port_ = ntohs(address.sin_port);
    listener_ = static_cast<std::uintptr_t>(s);
}

ControllerServer::~ControllerServer() {
    stopping_ = true;
    if (listener_ != ~static_cast<std::uintptr_t>(0)) closesocket(static_cast<SOCKET>(listener_));
    for (auto& t : clients_) if (t.joinable()) t.join();
}

void ControllerServer::enqueue(json request) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (commands_.size() >= kMaxQueued) throw std::runtime_error("queue full");
    commands_.push_back(std::move(request));
}

void ControllerServer::client_loop(std::uintptr_t handle) {
    const SOCKET s = static_cast<SOCKET>(handle);
    std::atomic<bool> closed{false};
    try {
        std::string header, body;
        auto receive = [&](int& kind, std::string& payload, bool* idle) {
            if (!read_exact(s, header, 4, closed, idle)) return false;
            const std::uint32_t size = static_cast<unsigned char>(header[0]) | (static_cast<unsigned char>(header[1]) << 8) | (static_cast<unsigned char>(header[2]) << 16) |
                                       (static_cast<std::uint32_t>(static_cast<unsigned char>(header[3])) << 24);
            if (size < 1 || size > kMaxPacket) return false;
            if (!read_exact(s, body, size, closed)) return false;
            kind = static_cast<unsigned char>(body[0]);
            payload = body.substr(1);
            return true;
        };
        // the first packet is the token, within 3 seconds
        int kind = 0;
        std::string payload;
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
        bool idle = false;
        for (;;) {
            idle = false;
            if (receive(kind, payload, &idle)) break;
            if (!idle || std::chrono::steady_clock::now() > deadline || stopping_ || controller_.closed()) { closesocket(s); return; }
        }
        const json hello = json::parse(payload, nullptr, false);
        if (kind != 1 || !hello.is_object() || !hello.contains("token") || !constant_time_equal(hello["token"].is_string() ? hello["token"].get<std::string>() : hello["token"].dump(), controller_.token())) {
            closesocket(s);
            return;
        }
        long status_sequence = -1, snapshot_sequence = -1, eye_sequence = 0;
        while (!closed && !stopping_ && !controller_.closed()) {
            const Controller::Published published = controller_.published();
            if (published.status_sequence != status_sequence) {
                if (!send_all(s, published.status)) break;
                status_sequence = published.status_sequence;
            }
            if (published.snapshot_sequence != snapshot_sequence) {
                if (!published.snapshot.empty() && !send_all(s, published.snapshot)) break;
                snapshot_sequence = published.snapshot_sequence;
            }
            for (const auto& item : published.eye) {
                if (item.first <= eye_sequence) continue;
                if (!send_all(s, item.second)) { closed = true; break; }
                eye_sequence = item.first;
            }
            // requests from the window (waits up to 20 ms for the first byte, which is also the send loop's pace)
            idle = false;
            if (receive(kind, payload, &idle)) {
                if (kind != 1) break;
                const json request = json::parse(payload, nullptr, false);
                if (request.is_discarded()) break;
                try { enqueue(request); } catch (const std::exception&) { break; }
            } else if (!idle) {
                break;
            }
        }
        // a final status so a half-closing client (shutdown_controller) sees what happened
        if (!closed && controller_.closed()) { const auto last = controller_.published(); send_all(s, last.status); }
        shutdown(s, SD_SEND);
        char drain[4096];
        for (int i = 0; i < 50 && recv(s, drain, sizeof drain, 0) > 0; ++i) {}
    } catch (const std::exception&) {
    }
    closesocket(s);
}

void ControllerServer::accept_loop() {
    while (!stopping_ && !controller_.closed()) {
        fd_set read;
        FD_ZERO(&read);
        FD_SET(static_cast<SOCKET>(listener_), &read);
        timeval wait{0, 200000};
        if (select(0, &read, nullptr, nullptr, &wait) <= 0) continue;
        SOCKET client = accept(static_cast<SOCKET>(listener_), nullptr, nullptr);
        if (client == INVALID_SOCKET) continue;
        std::lock_guard<std::mutex> lock(clients_mutex_);
        clients_.emplace_back([this, client] { ++live_clients_; client_loop(static_cast<std::uintptr_t>(client)); --live_clients_; });
    }
}

// A failure of one pass is written to %TEMP%\t98-controller-crash.log and the next pass goes on: one bad request or poll must not end the reception.
static void log_failure(const char* where, const char* what) {
    wchar_t temp[MAX_PATH] = {0};
    GetTempPathW(MAX_PATH, temp);
    std::ofstream log(std::filesystem::path(temp) / "t98-controller-crash.log", std::ios::app);
    SYSTEMTIME t;
    GetLocalTime(&t);
    log << t.wYear << "-" << t.wMonth << "-" << t.wDay << " " << t.wHour << ":" << t.wMinute << ":" << t.wSecond << " " << where << " threw: " << what << "\n";
}

// the accepting thread is joined whatever happens
struct AcceptingGuard {
    std::thread& thread;
    ~AcceptingGuard() { if (thread.joinable()) thread.join(); }
};

void ControllerServer::run() {
    std::thread accepting([this] { accept_loop(); });
    AcceptingGuard guard{accepting};
    double next_poll = 0;
    auto now = [] { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); };
    while (!stopping_ && !controller_.closed()) {
        json request;
        bool have = false;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            if (!commands_.empty()) { request = std::move(commands_.front()); commands_.pop_front(); have = true; }
        }
        if (have) { try { controller_.handle(request); } catch (const std::exception& e) { log_failure("handle", e.what()); } catch (...) { log_failure("handle", "unknown"); } }
        else std::this_thread::sleep_for(std::chrono::milliseconds(20));
        if (now() >= next_poll) {
            try { controller_.poll(); } catch (const std::exception& e) { log_failure("poll", e.what()); } catch (...) { log_failure("poll", "unknown"); }
            next_poll = now() + 0.1;
        }
    }
    stopping_ = true;
    controller_.close();   // the last status goes out to the clients that are still connected
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    if (accepting.joinable()) accepting.join();
}

}  // namespace t98
