/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_mixer: stdin {"settings": {...}, "ops": [{"op":"enqueue","channel","pcm"(hex),"preview","now"} | {"op":"render","now"}]} -> {"out": [null | {"pcm": hex, "channels": [...]}, ...]}
#include <iostream>
#include <iterator>

#include "live_mixer.hpp"
#include "json.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

static std::string from_hex(const std::string& t) { std::string o; for (size_t i = 0; i + 1 < t.size(); i += 2) o.push_back(static_cast<char>(std::stoi(t.substr(i, 2), nullptr, 16))); return o; }
static std::string to_hex(const std::string& s) { static const char* d = "0123456789abcdef"; std::string o; for (unsigned char c : s) { o.push_back(d[c >> 4]); o.push_back(d[c & 15]); } return o; }

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        LiveMixer mixer;
        const auto& s = request["settings"];
        for (int c : s["solo"]) mixer.solo.insert(c);
        for (int c : s["mute"]) mixer.mute.insert(c);
        for (int c : s["priority"]) mixer.priority.insert(c);
        mixer.duck_gain = s["duck_gain"]; mixer.gain = s["gain"]; mixer.prefill_frames = s["prefill"]; mixer.max_playback = s["max_playback"];
        mixer.set_playback_mode(s.value("playback_mode", std::string("simultaneous")), 0.0);
        json out = json::array();
        for (const auto& op : request["ops"]) {
            if (op["op"] == "mode") { mixer.set_playback_mode(op["mode"], op["now"]); continue; }
            if (op["op"] == "enqueue") { mixer.enqueue(op["channel"], from_hex(op["pcm"]), op["preview"], op["now"]); continue; }
            const auto r = mixer.render(op["now"]);
            if (!r) { out.push_back(nullptr); continue; }
            out.push_back(json{{"pcm", to_hex(r->pcm)}, {"channels", json(r->channels)}});
        }
        std::cout << json{{"ok", true}, {"out", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
