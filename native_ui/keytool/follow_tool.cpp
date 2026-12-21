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
// keytool_follow: stdin {"in": pcm16 file, "out": file, "chunks": [samples...]} -> runs the listening follower over the chunks. tests/test_keytool_follow_native.py (core.audio.listening_agc.ListeningAgc).
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "listening_follow.hpp"

using json = nlohmann::ordered_json;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        std::ifstream in(request["in"].get<std::string>(), std::ios::binary);
        std::vector<std::int16_t> pcm;
        { std::string bytes((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()); pcm.resize(bytes.size() / 2); std::memcpy(pcm.data(), bytes.data(), pcm.size() * 2); }
        t98::keytool::ListeningFollower follower(request.value("rate", 48000u));
        std::vector<std::int16_t> all;
        std::size_t at = 0;
        for (const auto& c : request["chunks"]) {
            const std::size_t n = std::min<std::size_t>(c.get<std::size_t>(), pcm.size() - at);
            const auto part = follower.process(pcm.data() + at, n);
            all.insert(all.end(), part.begin(), part.end());
            at += n;
        }
        std::ofstream out(request["out"].get<std::string>(), std::ios::binary);
        out.write(reinterpret_cast<const char*>(all.data()), static_cast<std::streamsize>(all.size() * 2));
        std::cout << json{{"ok", true}, {"samples", all.size()}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
