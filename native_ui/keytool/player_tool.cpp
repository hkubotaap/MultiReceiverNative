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
// keytool_player: stdin {"raw", "edu", "key", "options", "seek": 0..1 | null, "pause": true | null} -> plays the recording at volume 0 through the real waveOut device and reports what the player did
// (the decoded length, whether it finished and how long it took, the position after a pause and a seek). tests/test_keytool_player_native.py.
#include <chrono>
#include <iostream>
#include <iterator>
#include <thread>
#include <filesystem>
#include <fstream>

#include "json.hpp"
#include "player.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;
using Clock = std::chrono::steady_clock;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        Player player;
        player.set_volume(0.f);
        Player::Source source;
        source.raw = request["raw"];
        source.edu = request.value("edu", std::string());
        source.key = request["key"].get<long long>();
        source.options = request["options"];
        source.repo_root=request.value("repo",std::string());
        const bool headless=request.value("headless",false);
        const auto start = Clock::now();
        player.load(source, !headless);
        json out = {{"ok", true}};
        auto seconds = [&] { return std::chrono::duration<double>(Clock::now() - start).count(); };
        while (seconds() < request.value("decode_timeout",8.)) { if (!player.state().decoding && player.state().loaded) break; std::this_thread::sleep_for(std::chrono::milliseconds(5)); }
        Player::State s = player.state();
        out["decoded"] = s.decoded; out["expected"] = s.expected; out["decode_seconds"] = seconds(); out["error"] = s.error;
        if(headless){
            if(request.contains("out48")){auto pcm=player.raw_audio();std::ofstream file(std::filesystem::u8path(request["out48"].get<std::string>()),std::ios::binary);file.write(reinterpret_cast<const char*>(pcm.data()),pcm.size()*2);}
            std::cout<<out.dump()<<std::endl;return 0;
        }
        if (request.contains("pause") && request["pause"].get<bool>()) {
            std::this_thread::sleep_for(std::chrono::milliseconds(700));
            player.pause();
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            const auto paused = player.state();
            out["paused_position"] = paused.position; out["paused_playing"] = paused.playing;
        }
        if (request.contains("seek") && !request["seek"].is_null()) {
            player.seek(request["seek"].get<double>());
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            out["seeked_position"] = player.state().position;
            player.play();
        } else if (request.contains("pause") && request["pause"].get<bool>()) player.play();
        const auto playing_from = Clock::now();
        while (std::chrono::duration<double>(Clock::now() - playing_from).count() < 20) { if (player.state().finished) break; std::this_thread::sleep_for(std::chrono::milliseconds(20)); }
        s = player.state();
        out["finished"] = s.finished; out["final_position"] = s.position; out["play_seconds"] = std::chrono::duration<double>(Clock::now() - playing_from).count(); out["error_after"] = s.error;
        std::cout << out.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
