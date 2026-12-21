/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_packets: stdin {"cases": [{"kind": "voice|result|request", "hex": "...", "encode": {...}?}]} -> {"results": [...]}
// tests/test_audio_packets.py compares each decode (and the re-encode) with ipc/message_schema.py.
#include <iostream>
#include <iterator>

#include "voice_packets.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

namespace {
std::string from_hex(const std::string& text) {
    std::string out;
    for (std::size_t i = 0; i + 1 < text.size(); i += 2) out.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
    return out;
}
std::string to_hex(const std::string& bytes) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (unsigned char c : bytes) { out.push_back(digits[c >> 4]); out.push_back(digits[c & 15]); }
    return out;
}
}  // namespace

int main() {
    const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
    json results = json::array();
    for (const auto& item : request["cases"]) {
        const std::string kind = item["kind"], bytes = from_hex(item["hex"].get<std::string>());
        json out = json::object();
        std::string error, again;
        if (kind == "voice") {
            VoiceBurst p;
            if (decode_voice_burst(bytes, p, &error)) {
                out = {{"sequence", p.sequence}, {"channel_id", p.channel_id}, {"call_stat", p.call_stat}, {"key_id", p.key_id}, {"burst_index", p.burst_index}, {"payload_format", p.payload_format},
                       {"payload", to_hex(p.payload)}, {"quality", p.quality ? *p.quality : json(nullptr)}};
                std::string e2;
                out["reencoded"] = encode_voice_burst(p, again, &e2) ? json(to_hex(again)) : json(nullptr);
            } else out = {{"error", error}};
        } else if (kind == "result") {
            SecretResult p;
            if (decode_secret_result(bytes, p, &error)) {
                out = {{"sequence", p.sequence}, {"channel_id", p.channel_id}, {"session_id", p.session_id}, {"resolved_key", p.resolved_key}, {"result_source", p.result_source}};
                std::string e2;
                out["reencoded"] = encode_secret_result(p, again, &e2) ? json(to_hex(again)) : json(nullptr);
            } else out = {{"error", error}};
        } else {
            SecretRequest p;
            if (decode_secret_request(bytes, p, &error)) {
                out = {{"sequence", p.sequence}, {"channel_id", p.channel_id}, {"session_id", p.session_id}, {"current_key", p.current_key}, {"burst_count", p.burst_count}, {"payload", to_hex(p.payload)}};
                std::string e2;
                out["reencoded"] = encode_secret_request(p, again, &e2) ? json(to_hex(again)) : json(nullptr);
            } else out = {{"error", error}};
        }
        results.push_back(out);
    }
    std::cout << json{{"results", results}}.dump() << std::endl;
    return 0;
}
