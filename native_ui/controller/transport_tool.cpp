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
// controller_transport receive <endpoint> <seconds>   prints READY, then each message received as hex, one per line
// controller_transport serve <endpoint>               prints READY, then sends each hex line of stdin as a message, printing 0/1
#include <chrono>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <string>

#include "transport.hpp"

namespace {
std::string to_hex(const std::string& bytes) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (unsigned char c : bytes) { out += digits[c >> 4]; out += digits[c & 15]; }
    return out;
}
std::string from_hex(const std::string& hex) {
    std::string out;
    for (std::size_t i = 0; i + 1 < hex.size(); i += 2) out += static_cast<char>(std::stoi(hex.substr(i, 2), nullptr, 16));
    return out;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) return 2;
    std::string error;
    if (!std::strcmp(argv[1], "receive") && argc >= 4) {
        auto receiver = t98::MessageReceiver::open(argv[2], &error);
        if (!receiver) { std::fprintf(stderr, "%s\n", error.c_str()); return 1; }
        std::printf("READY\n");
        std::fflush(stdout);
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(static_cast<int>(std::atof(argv[3]) * 1000));
        while (std::chrono::steady_clock::now() < deadline) {
            const auto message = receiver->recv(100);
            if (message) { std::printf("%s\n", to_hex(*message).c_str()); std::fflush(stdout); }
        }
        std::printf("CLIENTS %zu\n", receiver->client_count());
        return 0;
    }
    if (!std::strcmp(argv[1], "serve")) {
        auto server = t98::PushServer::open(argv[2], &error);
        if (!server) { std::fprintf(stderr, "%s\n", error.c_str()); return 1; }
        std::printf("READY\n");
        std::fflush(stdout);
        std::string line;
        while (std::getline(std::cin, line)) {
            std::printf("%d\n", server->send(from_hex(line)) ? 1 : 0);
            std::fflush(stdout);
        }
        return 0;
    }
    return 2;
}
