/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_recording: stdin {"repo_root"?, "data_dir", "frequency", "start", "id_suffix", "policy": {...}, "discard": bool, "steps": [{"packet": hex, "pcm": hex, "now", "key", "session_id", "options", "confirmed"}]}
// -> {"kept", "frames", "samples", "user_code", "paths": [...]}. tests/test_audio_recording_native.py compares the files with core.audio.recordings.CallRecording.
#include <chrono>
#include <iostream>
#include <iterator>
#include <thread>

#include "call_recording.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

namespace {
std::string from_hex(const std::string& text) {
    std::string out;
    for (std::size_t i = 0; i + 1 < text.size(); i += 2) out.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
    return out;
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        RecordingPolicy policy;
        policy.min_duration_seconds = request["policy"]["min_seconds"].get<double>();
        policy.min_crc_percent = request["policy"]["min_crc"].get<int>();
        policy.record_frame_bits = request["policy"]["frame_bits"].get<bool>();
        policy.ralcwi_decode = request["policy"].value("ralcwi_decode", false);
        policy.ralcwi_audio = request["policy"].value("ralcwi_audio", false);
        std::unique_ptr<RalcwiModels> models;   // RALCWI recordings decode the call: "repo_root" is the folder with python/ and vocoders/
        if (request.contains("repo_root")) {
            models = std::make_unique<RalcwiModels>(request["repo_root"].get<std::string>());
            models->start();
            for (int i = 0; i < 600 && models->state() == RalcwiModels::State::Loading; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(100));
            if (models->state() != RalcwiModels::State::Ready) throw std::runtime_error("models: " + models->error());
            policy.ralcwi_models = models.get();
        }
        std::unique_ptr<CallRecording> recording;
        for (const auto& step : request["steps"]) {
            VoiceBurst packet;
            std::string error;
            if (!decode_voice_burst(from_hex(step["packet"].get<std::string>()), packet, &error)) continue;
            const std::string pcm_bytes = from_hex(step["pcm"].get<std::string>());
            std::vector<std::int16_t> pcm(reinterpret_cast<const std::int16_t*>(pcm_bytes.data()), reinterpret_cast<const std::int16_t*>(pcm_bytes.data()) + pcm_bytes.size() / 2);
            if (!recording) recording = std::make_unique<CallRecording>(request["data_dir"].get<std::string>(), packet, request["frequency"].get<long long>(), step["now"].get<double>(), policy, request["id_suffix"].get<std::string>());
            const json options = step["options"];
            recording->write(packet, pcm, step["now"].get<double>(), step["key"].get<long long>(), step["session_id"].is_null() ? std::nullopt : std::optional<long long>(step["session_id"].get<long long>()),
                             step["options"].is_null() ? nullptr : &options, step["confirmed"].get<bool>());
        }
        json out = json::object();
        if (recording) {
            recording->close(request["discard"].get<bool>());
            out = {{"kept", recording->kept()}, {"frames", recording->frames()}, {"samples", recording->samples_written()}, {"user_code", recording->user_code() ? json(*recording->user_code()) : json(nullptr)}};
        }
        std::cout << json{{"ok", true}, {"result", out}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
