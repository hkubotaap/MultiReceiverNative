/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_ralcwi_live <repo_root>   (JSON on stdin)
//   {"options": {...}, "steps": [{"now": t, "channel": c, "call_stat": 0|1, "quality": {...}, "payload_hex": hex} | {"idle": t}]}
// -> {"ok": true, "out": [{"pcm": [int16...], "reason": text, "actions": [...], "new_call": bool} | {}]}
// The live RALCWI path of the audio service (ralcwi_playback.cpp), 8 kHz before the interpolation.
// Differential test against LiveRalcwi: app/tests/test_ralcwi_live_native.py
#include <chrono>
#include <iostream>
#include <iterator>
#include <thread>

#include "json.hpp"
#include "ralcwi_playback.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main(int argc, char** argv) {
    if (argc != 2) { std::cerr << "usage: audio_ralcwi_live <repo_root> < steps.json\n"; return 2; }
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        RalcwiModels models(argv[1]);
        models.start();
        for (int i = 0; i < 600 && models.state() == RalcwiModels::State::Loading; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(100));
        if (models.state() != RalcwiModels::State::Ready) throw std::runtime_error("models: " + models.error());
        RalcwiLive live(models);
        const json options = request.value("options", json::object());
        json out = json::array();
        for (const auto& step : request["steps"]) {
            if (step.contains("idle")) { live.idle(step["idle"].get<double>()); out.push_back(json::object()); continue; }
            VoiceBurst packet;
            packet.channel_id = static_cast<std::uint16_t>(step.value("channel", 0));
            packet.call_stat = static_cast<std::uint8_t>(step.value("call_stat", 0));
            packet.payload_format = static_cast<std::uint8_t>(step.value("payload_format", 1));
            const std::string text = step["payload_hex"];
            for (size_t i = 0; i + 1 < text.size(); i += 2) packet.payload.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
            packet.quality = step["quality"];
            const RalcwiOutput result = live.feed(packet, options, step["now"].get<double>());
            out.push_back({{"pcm", result.pcm}, {"reason", result.reason}, {"actions", result.actions}, {"new_call", result.new_call}});
        }
        std::cout << json{{"ok", true}, {"out", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
