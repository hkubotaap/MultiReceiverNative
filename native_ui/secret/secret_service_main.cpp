/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// secret_service_native.exe: std_t98_multi_secret_service.py in C++. It listens for key search requests (the audio service connects to the request endpoint), searches with the C linear
// engine and the hybrid network (onnxruntime), answers on the result endpoint (one consumer) and publishes the channel's secret status.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <chrono>
#include <cstdlib>
#include <deque>
#include <filesystem>
#include <iostream>
#include <map>
#include <string>
#include <thread>

extern "C" {
#include "ipc_tcp.h"
}

#include "json.hpp"
#include "secret_cracker.hpp"
#include "u8fs.hpp"
#include "voice_packets.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {

std::string env(const char* name) {
    char* value = nullptr;
    std::size_t size = 0;
    std::string out;
    if (_dupenv_s(&value, &size, name) == 0 && value) out = value;
    free(value);
    return out;
}

const char* label_of(int source) {
    switch (source) {
        case secret::kResultCurrentKey: return "Current Key Verified";
        case secret::kResultGlobalCache: return "Global Cache Hit";
        case secret::kResultFullSearch: return "Full Search Hit";
        default: return "Search Miss";
    }
}

// UdsSeqpacketReceiver over TCP: a listener that takes any number of clients; each message is behind a 4-byte big-endian length
class Receiver {
public:
    bool open(const sockaddr_in& address) {
        listener_ = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (listener_ == INVALID_SOCKET) return false;
        int exclusive = 1;   // a leftover secret service must not share the port and swallow requests
        setsockopt(listener_, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive), sizeof exclusive);
        if (bind(listener_, reinterpret_cast<const sockaddr*>(&address), sizeof address) || listen(listener_, 8)) return false;
        ipc_nonblocking(listener_);
        return true;
    }
    ~Receiver() { for (auto& [s, buf] : clients_) closesocket(s); if (listener_ != INVALID_SOCKET) closesocket(listener_); }
    // the next whole message, waiting up to timeout_ms
    bool recv(std::string& message, int timeout_ms) {
        if (take(message)) return true;
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
        while (true) {
            fd_set readable;
            FD_ZERO(&readable);
            FD_SET(listener_, &readable);
            for (auto& [s, buf] : clients_) FD_SET(s, &readable);
            const auto left = std::chrono::duration_cast<std::chrono::microseconds>(deadline - std::chrono::steady_clock::now()).count();
            timeval wait{0, static_cast<long>(std::max<long long>(0, left))};
            if (select(0, &readable, nullptr, nullptr, &wait) <= 0) return false;
            if (FD_ISSET(listener_, &readable)) accept_pending();
            for (auto it = clients_.begin(); it != clients_.end();) {
                const SOCKET s = it->first;
                if (FD_ISSET(s, &readable) && !drain(s, it->second)) { closesocket(s); it = clients_.erase(it); } else ++it;
            }
            if (take(message)) return true;
            if (std::chrono::steady_clock::now() >= deadline) return false;
        }
    }
private:
    void accept_pending() {
        while (true) {
            const SOCKET client = accept(listener_, nullptr, nullptr);
            if (client == INVALID_SOCKET) return;
            ipc_nonblocking(client);
            clients_[client];
        }
    }
    static bool drain(SOCKET s, std::string& buffer) {
        char chunk[65536];
        const int n = ::recv(s, chunk, sizeof chunk, 0);
        if (n == 0) return false;
        if (n < 0) return WSAGetLastError() == WSAEWOULDBLOCK;
        buffer.append(chunk, static_cast<std::size_t>(n));
        return buffer.size() < IPC_MAX_MESSAGE;
    }
    // frames from the clients' buffers, in the order they are found
    bool take(std::string& message) {
        if (!ready_.empty()) { message = std::move(ready_.front()); ready_.pop_front(); return true; }
        for (auto& [s, buffer] : clients_) {
            while (buffer.size() >= 4) {
                const std::size_t length = (static_cast<unsigned char>(buffer[0]) << 24) | (static_cast<unsigned char>(buffer[1]) << 16) | (static_cast<unsigned char>(buffer[2]) << 8) | static_cast<unsigned char>(buffer[3]);
                if (length > IPC_MAX_MESSAGE || buffer.size() < 4 + length) break;
                ready_.push_back(buffer.substr(4, length));
                buffer.erase(0, 4 + length);
            }
        }
        if (ready_.empty()) return false;
        message = std::move(ready_.front());
        ready_.pop_front();
        return true;
    }
    SOCKET listener_ = INVALID_SOCKET;
    std::map<SOCKET, std::string> clients_;
    std::deque<std::string> ready_;
};

bool parse(const std::string& text, sockaddr_in& address) { return ipc_parse_endpoint(text.c_str(), &address) == 0; }

}  // namespace

int main(int argc, char** argv) {
    bool headless = false;
    std::string status_endpoint, models_dir, app_root;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto value = [&]() -> std::string { return i + 1 < argc ? std::string(argv[++i]) : std::string(); };
        if (arg == "--headless") headless = true;
        else if (arg == "--status-socket") status_endpoint = value();
        else if (arg == "--models-dir") models_dir = value();
        else if (arg == "--app-root") app_root = value();
    }
    if (app_root.empty()) {   // native_ui/bin/secret_service_native.exe beside ../../app
        wchar_t module[MAX_PATH] = {0};
        GetModuleFileNameW(nullptr, module, MAX_PATH);
        app_root = (std::filesystem::path(module).parent_path().parent_path().parent_path() / "app").u8string();
    }
    if (models_dir.empty()) models_dir = (std::filesystem::path(P(app_root)) / "models" / "secret_voice").u8string();
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    std::string request_endpoint = env("STD_T98_MULTI_SECRET_REQUEST_SOCKET"), result_endpoint = env("STD_T98_MULTI_SECRET_RESULT_SOCKET");
    if (request_endpoint.empty()) request_endpoint = "127.0.0.1:48814";
    if (result_endpoint.empty()) result_endpoint = "127.0.0.1:48815";
    sockaddr_in request_address{}, result_address{};
    if (!parse(request_endpoint, request_address) || !parse(result_endpoint, result_address)) { std::cerr << "bad secret endpoint\n"; return 2; }

    std::shared_ptr<secret::HybridModel> model;
    try {
        namespace fs = std::filesystem;
        const std::string dll_override = env("STD_T98_ONNXRUNTIME_DLL");
        const fs::path root = fs::path(P(app_root)).parent_path();
        const fs::path dll = dll_override.empty() ? root / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll" : P(dll_override);
        const fs::path path = fs::path(P(models_dir)) / "ambe2_hybrid.onnx";
        for (const fs::path& needed : {dll, path}) if (!fs::exists(needed)) throw std::runtime_error("missing " + needed.u8string());
        const unsigned cores = std::thread::hardware_concurrency();   // half the cores: a search must not starve the SDR's real-time DSP
        model = std::make_shared<secret::HybridModel>(dll.wstring(), path.wstring(), static_cast<int>(std::max(1u, (cores ? cores : 4) / 2)));
    } catch (const std::exception& e) {
        std::cerr << "secret service: " << e.what() << "\n";
        return 1;
    }
    secret::SecretCracker cracker(model);

    Receiver receiver;
    if (!receiver.open(request_address)) { std::cerr << "IPC port " << request_endpoint << " is already in use by another process\n"; return 1; }
    Server results{INVALID_SOCKET, INVALID_SOCKET, {nullptr, 0, 0}};
    if (ipc_server_open(&results, &result_address)) { std::cerr << "IPC port " << result_endpoint << " is already in use by another process\n"; return 1; }
    Status status{INVALID_SOCKET, {nullptr, 0, 0}, 0, 0};
    if (!status_endpoint.empty()) {
        sockaddr_in address{};
        if (parse(status_endpoint, address)) {
            status.socket = ipc_connect(&address, 50, 1000);
            if (status.socket != INVALID_SOCKET) { ipc_nonblocking(status.socket); status.source = 4; }   // STATUS_SOURCE_SECRET
        }
    }
    auto publish = [&](int channel, const json& payload) {
        if (status.socket == INVALID_SOCKET) return;
        const std::string text = payload.dump(-1, ' ', true);
        ipc_status_publish(channel, text.c_str(), text.size(), &status);
    };
    if (!headless) {
        std::cout << "Secret service listening for crack requests on " << request_endpoint << "\n";
        std::cout << "Secret service publishing results on " << result_endpoint << "\n";
        std::cout << "Secret models loaded from " << models_dir << std::endl;
    }
    publish(0, {{"event", "service_started"}, {"service", "secret"}, {"request_socket", request_endpoint}, {"result_socket", result_endpoint}, {"models_dir", models_dir}});

    const std::string stop_file = env("STD_T98_SECRET_STOP_FILE");
    std::string message, error;
    while (true) {
        if (!stop_file.empty() && std::filesystem::exists(P(stop_file))) break;
        if (!receiver.recv(message, 100)) continue;
        audio::SecretRequest request;
        if (!audio::decode_secret_request(message, request, &error)) { std::cerr << "secret request: " << error << "\n"; continue; }
        secret::Resolution resolution;
        try {
            resolution = cracker.resolve_key(request.current_key, request.payload, request.burst_count);
        } catch (const std::exception& e) { std::cerr << "secret search: " << e.what() << "\n"; continue; }
        audio::SecretResult result;
        result.sequence = request.sequence;
        result.channel_id = request.channel_id;
        result.session_id = request.session_id;
        result.resolved_key = resolution.resolved_key;
        result.result_source = static_cast<std::uint8_t>(resolution.result_source);
        std::string bytes;
        if (audio::encode_secret_result(result, bytes, &error)) ipc_server_send(reinterpret_cast<const std::uint8_t*>(bytes.data()), bytes.size(), &results);
        const std::uint32_t effective = resolution.resolved_key ? resolution.resolved_key : request.current_key;
        json cache = json::array();
        for (std::size_t i = 0; i < resolution.cache_keys.size() && i < 5; ++i) cache.push_back(resolution.cache_keys[i]);
        publish(request.channel_id, {{"event", "channel_state"}, {"secret_status", label_of(resolution.result_source)}, {"secret_key", effective}, {"secret_series", effective >> 15}, {"secret_code", effective & 0x7fff}, {"secret_cache_keys", cache}});
    }
    return 0;
}
