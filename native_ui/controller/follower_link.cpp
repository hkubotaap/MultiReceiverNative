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
#include "follower_link.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "process.hpp"
#include "u8fs.hpp"

namespace t98 {
using nlohmann::json;
namespace fs = std::filesystem;

struct FollowerLink::Impl {
    std::unique_ptr<Child> child;
    SOCKET socket = INVALID_SOCKET;
    std::mutex send_mutex;
};

namespace {

std::string packet(int kind, const std::string& payload) {
    const std::uint32_t size = static_cast<std::uint32_t>(payload.size() + 1);
    std::string out(4, '\0');
    for (int i = 0; i < 4; ++i) out[static_cast<std::size_t>(i)] = static_cast<char>((size >> (8 * i)) & 0xFF);
    out += static_cast<char>(kind);
    return out + payload;
}

bool send_all(SOCKET s, const std::string& data) {
    std::size_t sent = 0;
    while (sent < data.size()) {
        const int n = send(s, data.data() + sent, static_cast<int>(data.size() - sent), 0);
        if (n <= 0) return false;
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

bool recv_exact(SOCKET s, std::string& out, std::size_t size, const std::atomic<bool>& stop) {
    out.assign(size, '\0');
    std::size_t got = 0;
    while (got < size) {
        fd_set read;
        FD_ZERO(&read);
        FD_SET(s, &read);
        timeval wait{0, 100000};
        const int ready = select(0, &read, nullptr, nullptr, &wait);
        if (ready < 0) return false;
        if (ready == 0) { if (stop) return false; continue; }
        const int n = recv(s, out.data() + got, static_cast<int>(size - got), 0);
        if (n <= 0) return false;
        got += static_cast<std::size_t>(n);
    }
    return true;
}

}  // namespace

FollowerLink::FollowerLink(FollowerOptions options) : options_(std::move(options)), impl_(std::make_unique<Impl>()) {}

FollowerLink::~FollowerLink() { stop(); }

bool FollowerLink::start(std::string* error) {
    SpawnSpec spec;
    spec.name = "follower";
    spec.program = options_.python;
    spec.args = {(fs::path(options_.app_root) / L"tools" / L"native_controller.py").wstring(), L"--follower", L"--ready-file", P(options_.ready_file).wstring(), L"--parent-pid",
                 std::to_wstring(options_.parent_pid)};
    spec.working_dir = options_.app_root;
    spec.environment.push_back({L"PYTHONNOUSERSITE", L"1"});
    if (!options_.library_path.empty()) {
        std::wstring path(32767, L'\0');
        const DWORD n = GetEnvironmentVariableW(L"PATH", path.data(), static_cast<DWORD>(path.size()));
        path.resize(n);
        spec.environment.push_back({L"PATH", options_.library_path + L";" + path});
    }
    fs::remove(P(options_.ready_file));
    impl_->child = Child::spawn(spec, error);
    if (!impl_->child) return false;
    worker_ = std::thread([this] { run(); });
    return true;
}

void FollowerLink::run() {
    WSADATA data;
    WSAStartup(MAKEWORD(2, 2), &data);
    json session;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
    while (!stopping_) {
        if (impl_->child && impl_->child->poll()) {
            std::lock_guard<std::mutex> lock(mutex_);
            error_ = "the Python follower ended: " + impl_->child->log_tail();
            return;
        }
        std::ifstream in(P(options_.ready_file), std::ios::binary);
        if (in) {
            session = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), nullptr, false);
            if (session.is_object()) break;
        }
        if (std::chrono::steady_clock::now() > deadline) {
            std::lock_guard<std::mutex> lock(mutex_);
            error_ = "the Python follower did not become ready";
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    if (stopping_) return;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<u_short>(session["port"].get<int>()));
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(s, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0) {
        std::lock_guard<std::mutex> lock(mutex_);
        error_ = "cannot connect to the Python follower";
        closesocket(s);
        return;
    }
    if (!send_all(s, packet(1, json{{"token", session["token"]}}.dump()))) { closesocket(s); return; }
    impl_->socket = s;
    connected_ = true;
    sender_ = std::thread([this] { sender(); });
    std::string header, body;
    while (!stopping_ && recv_exact(s, header, 4, stopping_)) {
        const std::uint32_t size = static_cast<unsigned char>(header[0]) | (static_cast<unsigned char>(header[1]) << 8) | (static_cast<unsigned char>(header[2]) << 16) |
                                   (static_cast<std::uint32_t>(static_cast<unsigned char>(header[3])) << 24);
        if (size < 1 || size > 2 * 1024 * 1024 || !recv_exact(s, body, size, stopping_)) break;
        const int kind = static_cast<unsigned char>(body[0]);
        if (kind == 1) {   // the follower's status
            json status = json::parse(body.begin() + 1, body.end(), nullptr, false);
            if (status.is_object()) {
                std::lock_guard<std::mutex> lock(mutex_);
                status_ = std::move(status);
                ++status_count_;
            }
        } else if (kind == 3) {   // an eye-pattern packet for the window
            std::lock_guard<std::mutex> lock(mutex_);
            eye_.push_back(body.substr(1));
            if (eye_.size() > 64) eye_.pop_front();
        } else if (kind == 6) {   // a control the stack's owner is to carry out
            json call = json::parse(body.begin() + 1, body.end(), nullptr, false);
            if (call.is_object()) {
                std::lock_guard<std::mutex> lock(mutex_);
                calls_.push_back(std::move(call));
            }
        }
    }
    connected_ = false;
}

void FollowerLink::enqueue(std::string bytes, bool droppable) {
    std::lock_guard<std::mutex> lock(mutex_);
    constexpr std::size_t kLimit = 32 * 1024 * 1024;
    outgoing_bytes_ += bytes.size();
    outgoing_.push_back({std::move(bytes), droppable});
    for (auto it = outgoing_.begin(); outgoing_bytes_ > kLimit && it != outgoing_.end();) {   // the follower is behind: drop old packets, never requests
        if (it->droppable) { outgoing_bytes_ -= it->bytes.size(); it = outgoing_.erase(it); }
        else ++it;
    }
    wake_.notify_one();
}

void FollowerLink::sender() {
    for (;;) {
        Outgoing item;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_.wait_for(lock, std::chrono::milliseconds(200), [this] { return !outgoing_.empty() || stopping_; });
            if (outgoing_.empty()) { if (stopping_) return; continue; }
            item = std::move(outgoing_.front());
            outgoing_.pop_front();
            outgoing_bytes_ -= item.bytes.size();
        }
        if (!send_all(impl_->socket, item.bytes)) return;
    }
}

long FollowerLink::send(json request) {
    const long serial = ++serial_;
    request["serial"] = serial;
    enqueue(packet(1, request.dump()), false);   // before the connection is up, the requests wait in the queue
    return serial;
}

void FollowerLink::feed_packet(const std::string& raw) {
    if (connected_) enqueue(packet(4, raw), true);
}

void FollowerLink::feed_processes(const json& views) {
    if (connected_) enqueue(packet(5, views.dump()), false);
}

std::vector<json> FollowerLink::take_calls() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<json> out(calls_.begin(), calls_.end());
    calls_.clear();
    return out;
}

std::vector<std::string> FollowerLink::take_eye_packets() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<std::string> out(eye_.begin(), eye_.end());
    eye_.clear();
    return out;
}

std::optional<json> FollowerLink::status() {
    std::lock_guard<std::mutex> lock(mutex_);
    return status_;
}

std::string FollowerLink::last_error() {
    std::lock_guard<std::mutex> lock(mutex_);
    return error_;
}

void FollowerLink::stop() {
    if (connected_ && impl_ && impl_->socket != INVALID_SOCKET) {   // let it save what it keeps (usage logs) before it is ended
        send(json{{"action", "shutdown"}});
        if (impl_->child) impl_->child->wait(8000);
    }
    stopping_ = true;
    wake_.notify_all();
    if (sender_.joinable()) sender_.join();
    if (worker_.joinable()) worker_.join();
    if (impl_ && impl_->socket != INVALID_SOCKET) {
        shutdown(impl_->socket, SD_BOTH);
        closesocket(impl_->socket);
        impl_->socket = INVALID_SOCKET;
    }
    if (impl_ && impl_->child && !impl_->child->poll()) {
        impl_->child->terminate();
        impl_->child->wait(5000);
    }
}

}  // namespace t98
