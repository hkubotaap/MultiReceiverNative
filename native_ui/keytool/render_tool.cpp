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
// keytool_render: stdin {"raw", "edu": path|null, "key", "options": {...}, "secret_header": true} -> {"ok", "frames", "pieces", "out8": file, "out48": file, "error"}; the two PCM files are written to
// the paths of "out8" / "out48" (int16 little-endian). tests/test_keytool_render_native.py compares them with core.audio.offline_render.render.
#include <windows.h>

#include <fstream>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "offline_render.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        RawRecording raw = read_raw(request["raw"].get<std::string>());
        if (!raw.error.empty()) { std::cout << json{{"ok", false}, {"error", raw.error}}.dump() << std::endl; return 0; }
        std::optional<std::vector<json>> rows;
        if (request.contains("edu") && !request["edu"].is_null()) rows = load_edu_rows(request["edu"].get<std::string>());
        const std::size_t frame_count = raw.frames.size();
        std::unique_ptr<t98::audio::RalcwiModels> models;
        if (raw.codec == "ralcwi") {
            models = std::make_unique<t98::audio::RalcwiModels>(request["repo"].get<std::string>());
            models->start();
            for (int i = 0; i < 1200 && models->state() == t98::audio::RalcwiModels::State::Loading; ++i) Sleep(50);
            if (models->state() != t98::audio::RalcwiModels::State::Ready) { std::cout << json{{"ok", false}, {"error", models->error()}}.dump() << std::endl; return 0; }
        }
        OfflineRender render(raw.frames, rows, request["key"].get<long long>(), request["options"], request.contains("secret_override") ? std::optional<bool>(request["secret_override"].get<bool>()) : request.value("secret_header", true) ? raw.secret : std::nullopt, models.get(), raw.codec == "ralcwi");
        std::ofstream out8(t98::P(request["out8"].get<std::string>()), std::ios::binary), out48(t98::P(request["out48"].get<std::string>()), std::ios::binary);
        std::size_t pieces = 0;
        std::string error;
        Piece piece;
        const std::size_t chunk = request.value("chunk", 25);
        while (render.next(pieces == 0 ? static_cast<std::size_t>(request.value("first_chunk", 2)) : chunk, piece, &error)) {
            out8.write(reinterpret_cast<const char*>(piece.pcm8.data()), static_cast<std::streamsize>(piece.pcm8.size() * 2));
            out48.write(reinterpret_cast<const char*>(piece.pcm48.data()), static_cast<std::streamsize>(piece.pcm48.size() * 2));
            ++pieces;
        }
        std::cout << json{{"ok", error.empty()}, {"error", error}, {"frames", frame_count}, {"pieces", pieces}, {"max_frames", max_frames(frame_count, rows)}, {"secret", raw.secret ? json(*raw.secret) : json(nullptr)}, {"rows", rows ? json(rows->size()) : json(nullptr)}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
