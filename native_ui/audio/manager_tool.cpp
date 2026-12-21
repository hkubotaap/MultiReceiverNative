/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_recording_manager: stdin {"data_dir", "suffixes": [...], "items": [{packet, pcm, options, now, key, session_id}], "expire": [times]?} -> {"closed": [[raw path, kept]...], "open": n, "skipped": n}
// tests/test_audio_recording_native.py compares the files with core.audio.recordings.RecordingWorker.
#include <iostream>
#include <iterator>

#include "recording_manager.hpp"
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
        std::size_t next = 0;
        const auto suffixes = request["suffixes"];
        RecordingManager manager([&] { return next < suffixes.size() ? suffixes[next++].get<std::string>() : std::string("ffffffffffff"); });
        for (const auto& step : request["items"]) {
            if (step.contains("expire")) { manager.expire(step["expire"].get<double>()); continue; }
            RecordingItem item;
            std::string error;
            if (!decode_voice_burst(from_hex(step["packet"].get<std::string>()), item.packet, &error)) continue;
            const std::string pcm = from_hex(step["pcm"].get<std::string>());
            item.pcm.assign(reinterpret_cast<const std::int16_t*>(pcm.data()), reinterpret_cast<const std::int16_t*>(pcm.data()) + pcm.size() / 2);
            item.options = step["options"];
            item.now = step["now"].get<double>();
            item.key = step["key"].get<long long>();
            if (!step["session_id"].is_null()) item.session_id = step["session_id"].get<long long>();
            manager.handle(item);
        }
        const std::size_t open = manager.open_calls();
        manager.close_all();
        json closed = json::array();
        for (const auto& [path, kept] : manager.closed()) closed.push_back(json::array({path, kept}));
        std::cout << json{{"ok", true}, {"closed", closed}, {"open", open}, {"skipped", manager.skipped_calls()}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
