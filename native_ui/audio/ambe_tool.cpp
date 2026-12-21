/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_ambe: stdin {"calls": [{"agc_gain": g, "steps": [{"op": "decode|conceal|new_segment|close|secret", ...}]}]} -> {"calls": [[step results]]}.
// tests/test_audio_playback_native.py compares it with core.audio.native_playback.NativePlayback.
#include <iostream>
#include <iterator>

#include "ambe_call.hpp"
#include "call_audio.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

namespace {
std::string from_hex(const std::string& text) {
    std::string out;
    for (std::size_t i = 0; i + 1 < text.size(); i += 2) out.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
    return out;
}
std::string to_hex(const void* data, std::size_t size) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (std::size_t i = 0; i < size; ++i) { const unsigned char c = static_cast<const unsigned char*>(data)[i]; out.push_back(digits[c >> 4]); out.push_back(digits[c & 15]); }
    return out;
}
}  // namespace

int main() {
    const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
    json calls = json::array();
    for (const auto& call : request["calls"]) {
        AmbeCall decoder(call["agc_gain"].get<double>());
        Upsampler upsampler;
        json results = json::array();
        for (const auto& step : call["steps"]) {
            const std::string op = step["op"];
            json out = {{"op", op}};
            if (op == "decode") {
                VoiceBurst packet;
                std::string error;
                if (!decode_voice_burst(from_hex(step["packet"].get<std::string>()), packet, &error)) { out["taken"] = false; results.push_back(out); continue; }
                DecodedBurst decoded;
                out["taken"] = decoder.decode(packet, step["key"].get<long long>(), step["options"], decoded, &error);
                if (out["taken"].get<bool>()) {
                    out["pcm"] = to_hex(decoded.pcm.data(), decoded.pcm.size() * 2);
                    if (decoded.payloads) { json list = json::array(); for (const auto& p : *decoded.payloads) list.push_back(to_hex(p.data(), p.size())); out["payloads"] = list; } else out["payloads"] = nullptr;
                }
            } else if (op == "conceal") {
                const auto pcm = decoder.conceal_missing(step["frames"].get<long long>(), step["options"]);
                out["pcm"] = to_hex(pcm.data(), pcm.size() * 2);
            } else if (op == "upsample") {
                const std::string bytes = from_hex(step["pcm"].get<std::string>());
                const auto pcm = upsampler.upsample(reinterpret_cast<const std::int16_t*>(bytes.data()), bytes.size() / 2, step["hq"].get<bool>());
                out["pcm"] = to_hex(pcm.data(), pcm.size() * 2);
            } else if (op == "fill") {
                json chunks = json::array();
                for (const auto& chunk : lost_frame_fill(decoder, upsampler, step["quality"], step["options"], step["room"].get<long long>())) chunks.push_back(to_hex(chunk.data(), chunk.size() * 2));
                out["chunks"] = chunks;
            } else if (op == "new_segment") {
                decoder.new_segment();
            } else if (op == "close") {
                decoder.close_codec();
            } else if (op == "secret") {
                decoder.set_secret(step["value"].is_null() ? std::nullopt : std::optional<bool>(step["value"].get<bool>()));
            }
            out["reason"] = decoder.last_reason();
            out["actions"] = decoder.recording_actions();
            const auto secret = decoder.secret();
            out["secret"] = secret ? json(*secret) : json(nullptr);
            double gain, env, fast;
            decoder.agc(gain, env, fast);
            out["agc"] = json::array({gain, env, fast});
            results.push_back(out);
        }
        calls.push_back(results);
    }
    std::cout << json{{"calls", calls}}.dump() << std::endl;
    return 0;
}
