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
#include "key_tool.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <filesystem>
#include <fstream>
#include <iterator>

#include "json.hpp"
#include "u8fs.hpp"

#pragma comment(lib, "ws2_32.lib")
#pragma comment(lib, "user32.lib")

namespace t98 {
namespace key_tool {
namespace fs = std::filesystem;
using nlohmann::json;
namespace {

struct Instance { int port = 0; unsigned long pid = 0; std::string token; };

bool read_instance(const std::string& data_dir, Instance& out) {
    std::ifstream in(P(data_dir) / "key_tool_instance.json", std::ios::binary);
    if (!in) return false;
    const json info = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), nullptr, false);
    if (!info.is_object() || !info.contains("port") || !info.contains("pid") || !info.contains("token") || !info["port"].is_number() || !info["pid"].is_number() || !info["token"].is_string()) return false;
    out.port = static_cast<int>(info["port"].get<double>());
    out.pid = static_cast<unsigned long>(info["pid"].get<double>());
    out.token = info["token"].get<std::string>();
    return true;
}

bool alive(unsigned long pid) {
    HANDLE handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!handle) return false;
    DWORD code = 0;
    const bool ok = GetExitCodeProcess(handle, &code) && code == STILL_ACTIVE;
    CloseHandle(handle);
    return ok;
}

bool send(const std::string& data_dir, const json& payload) {
    Instance instance;
    if (!read_instance(data_dir, instance)) return false;
    WSADATA data;
    WSAStartup(MAKEWORD(2, 2), &data);
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return false;
    bool ok = false;
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<u_short>(instance.port));
    inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
    u_long nonblocking = 1;
    ioctlsocket(s, FIONBIO, &nonblocking);
    connect(s, reinterpret_cast<sockaddr*>(&address), sizeof address);   // CONNECT_TIMEOUT_SEC = 0.5
    fd_set writable;
    FD_ZERO(&writable);
    FD_SET(s, &writable);
    timeval connect_timeout{0, 500000};
    if (select(0, nullptr, &writable, nullptr, &connect_timeout) > 0) {
        nonblocking = 0;
        ioctlsocket(s, FIONBIO, &nonblocking);
        AllowSetForegroundWindow(instance.pid);   // only the foreground process may let another raise its window
        const DWORD timeout_ms = 4000;           // HANDLED_TIMEOUT_SEC + 1
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout_ms), sizeof timeout_ms);
        json message = payload;
        message["token"] = instance.token;
        const std::string line = message.dump(-1, ' ', false) + "\n";
        if (::send(s, line.data(), static_cast<int>(line.size()), 0) == static_cast<int>(line.size())) {
            char reply[16] = {0};
            const int n = recv(s, reply, sizeof reply - 1, 0);
            ok = n >= 2 && reply[0] == 'o' && reply[1] == 'k';
        }
    }
    closesocket(s);
    return ok;
}

}  // namespace

bool running(const std::string& data_dir) {
    Instance instance;
    return read_instance(data_dir, instance) && alive(instance.pid);
}

bool send_show(const std::string& data_dir) { return send(data_dir, {{"show", true}}); }
bool send_open(const std::string& data_dir, const std::string& recording) { return send(data_dir, {{"open", recording}}); }

}  // namespace key_tool
}  // namespace t98
