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
#include "instance_server.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <bcrypt.h>

#include <chrono>
#include <filesystem>
#include <fstream>

#include "json.hpp"
#include "u8fs.hpp"

#pragma comment(lib, "ws2_32.lib")
#pragma comment(lib, "bcrypt.lib")

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;
using json = nlohmann::json;

constexpr int kConnectTimeoutMs = 500, kHandledTimeoutMs = 3000;

void InstanceRequest::done() { { std::lock_guard<std::mutex> g(lock); handled = true; } cv.notify_all(); }
bool InstanceRequest::wait(int milliseconds) { std::unique_lock<std::mutex> g(lock); return cv.wait_for(g, std::chrono::milliseconds(milliseconds), [&] { return handled; }); }

InstanceServer::InstanceServer(const std::string& data_dir) : path_((fs::path(P(data_dir)) / "key_tool_instance.json").u8string()) {
    unsigned char random[16] = {0};
    BCryptGenRandom(nullptr, random, sizeof random, BCRYPT_USE_SYSTEM_PREFERRED_RNG);
    static const char* digits = "0123456789abcdef";
    for (const unsigned char b : random) { token_.push_back(digits[b >> 4]); token_.push_back(digits[b & 15]); }
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) throw std::runtime_error("cannot create the instance socket");
    int exclusive = 1;
    setsockopt(s, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive), sizeof exclusive);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
    address.sin_port = 0;
    if (bind(s, reinterpret_cast<sockaddr*>(&address), sizeof address) || listen(s, 4)) { closesocket(s); throw std::runtime_error("cannot listen for instance requests"); }
    int length = sizeof address;
    getsockname(s, reinterpret_cast<sockaddr*>(&address), &length);
    port_ = ntohs(address.sin_port);
    listener_ = s;
    thread_ = std::thread([this] { serve(); });
    std::error_code ec;
    fs::create_directories(P(path_).parent_path(), ec);
    const fs::path temporary = fs::path(P(path_)).replace_extension("." + std::to_string(GetCurrentProcessId()) + ".tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        out << json{{"port", port_}, {"pid", GetCurrentProcessId()}, {"token", token_}}.dump();
    }
    fs::rename(temporary, P(path_), ec);
    if (ec) { fs::remove(P(path_), ec); fs::rename(temporary, P(path_), ec); }
}

InstanceServer::~InstanceServer() {
    closed_ = true;
    if (listener_ != ~0ULL) closesocket(static_cast<SOCKET>(listener_));
    if (thread_.joinable()) thread_.join();
    std::error_code ec;
    std::ifstream in(P(path_), std::ios::binary);
    if (in) {
        const json info = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), nullptr, false);
        in.close();
        if (info.is_object() && info.value("pid", 0u) == GetCurrentProcessId()) fs::remove(P(path_), ec);
    }
}

void InstanceServer::serve() {
    while (!closed_) {
        const SOCKET connection = accept(static_cast<SOCKET>(listener_), nullptr, nullptr);
        if (connection == INVALID_SOCKET) return;
        std::thread([this, connection] { handle(connection); }).detach();
    }
}

void InstanceServer::handle(unsigned long long connection_id) {
    const SOCKET connection = static_cast<SOCKET>(connection_id);
    const DWORD timeout = kConnectTimeoutMs + kHandledTimeoutMs;
    setsockopt(connection, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof timeout);
    std::string line;
    char c;
    while (line.size() < 65536 && recv(connection, &c, 1, 0) == 1 && c != '\n') line.push_back(c);
    const json request = json::parse(line, nullptr, false);
    auto reply = [&](const char* text) { send(connection, text, static_cast<int>(std::strlen(text)), 0); };
    if (request.is_object() && request.value("token", std::string()) == token_ && ((request.contains("open") && request["open"].is_string()) || (!request.contains("open") && request.value("show", false)))) {
        auto item = std::make_shared<InstanceRequest>();
        if (request.contains("open")) item->target = request["open"].get<std::string>();
        { std::lock_guard<std::mutex> g(lock_); requests_.push_back(item); }
        reply(item->wait(kHandledTimeoutMs) ? "ok\n" : "busy\n");
    } else {
        reply("denied\n");
    }
    closesocket(connection);
}

std::vector<std::shared_ptr<InstanceRequest>> InstanceServer::take() {
    std::lock_guard<std::mutex> g(lock_);
    auto out = std::move(requests_);
    requests_.clear();
    return out;
}

}  // namespace keytool
}  // namespace t98
