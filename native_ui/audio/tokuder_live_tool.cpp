/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
 * Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
 *   connection of the model to the receiver (live playback).
 * Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// audio_tokuder_live <repo_root>   (JSON on stdin)
//   {"steps": [{"now": t, "channel": c, "quality": {...}} | {"idle": t} | {"sleep": seconds}]}
// -> {"ok": true, "out": [{"status": text, "call_quality": {...}} | {}], "pcm": {"<channel>": [int16...]}}
// The decoder works on its own thread, so which step hears a piece of speech varies: pcm is what each channel heard in total, in order.
// Differential test against LiveTokuder: app/tests/test_tokuder_live_native.py
#include <chrono>
#include <iostream>
#include <iterator>
#include <thread>

#include "tokuder_live.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main(int argc, char** argv) {
    if (argc != 2) { std::cerr << "usage: audio_tokuder_live <repo_root> < steps.json\n"; return 2; }
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        LiveTokuder live(argv[1]);
        live.prepare();
        std::this_thread::sleep_for(std::chrono::milliseconds(1500));   // the model has loaded
        std::map<int, std::vector<std::int16_t>> heard;
        json out = json::array();
        double last = 0;
        const auto collect = [&](double now) { for (auto& [channel, pcm] : live.idle(now)) heard[channel].insert(heard[channel].end(), pcm.begin(), pcm.end()); };
        for (const auto& step : request["steps"]) {
            if (step.contains("sleep")) { std::this_thread::sleep_for(std::chrono::duration<double>(step["sleep"].get<double>())); out.push_back(json::object()); continue; }
            if (step.contains("idle")) { last = step["idle"].get<double>(); collect(last); out.push_back(json::object()); continue; }
            VoiceBurst packet;
            packet.channel_id = static_cast<std::uint16_t>(step.value("channel", 0));
            packet.payload_format = 1;
            packet.payload.assign(36, '\0');
            packet.quality = step["quality"];
            last = step["now"].get<double>();
            const auto fed = live.feed(packet, last);
            heard[packet.channel_id].insert(heard[packet.channel_id].end(), fed.pcm.begin(), fed.pcm.end());
            out.push_back({{"status", fed.status}, {"call_quality", live.call_quality(packet.channel_id)}});
        }
        for (int i = 0; i < 4; ++i) { std::this_thread::sleep_for(std::chrono::milliseconds(300)); collect(last + 10 + i); }   // the rest
        json pcm = json::object();
        for (const auto& [channel, samples] : heard) pcm[std::to_string(channel)] = samples;
        std::cout << json{{"ok", true}, {"out", out}, {"pcm", pcm}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
