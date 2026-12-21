/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_repair <raw> <edu> <wav> <key> [options.json]
// -> {"ok": true, "repaired": bool} or {"ok": false, "error": text}. tests/test_recording_repair_native.py compares the files with core.audio.recording_repair.
#include <fstream>
#include <iostream>
#include <iterator>

#include "recording_repair.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main(int argc, char** argv) {
    if (argc != 5 && argc != 6) { std::cerr << "usage: audio_repair raw edu wav key [options.json]\n"; return 2; }
    try {
        RepairJob job;
        job.raw = std::filesystem::u8path(argv[1]);
        job.edu = std::filesystem::u8path(argv[2]);
        job.wav = std::filesystem::u8path(argv[3]);
        job.key = std::stoll(argv[4]);
        if (argc == 6) { std::ifstream in(argv[5], std::ios::binary); job.options = json::parse(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>())); }
        const bool repaired = repair_key_waiting_wav(job);
        std::cout << json{{"ok", true}, {"repaired", repaired}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
