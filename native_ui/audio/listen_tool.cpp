/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_listen: stdin {"steps": [{"values": {...}?, "pcm": hex?, "reset": true?}]} -> {"out": [hex | null]}; the enhancer lives across the steps.
#include <iostream>
#include <iterator>

#include "listen_enhancer.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        ListenEnhancer enhancer;
        json out = json::array();
        for (const auto& step : request["steps"]) {
            if (step.contains("values")) enhancer.configure(step["values"]);
            if (step.value("reset", false)) enhancer.reset();
            if (!step.contains("pcm")) { out.push_back(nullptr); continue; }
            std::string pcm;
            const std::string text = step["pcm"];
            for (size_t i = 0; i + 1 < text.size(); i += 2) pcm.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
            const std::string result = enhancer.process(pcm);
            static const char* d = "0123456789abcdef";
            std::string hex;
            for (unsigned char c : result) { hex.push_back(d[c >> 4]); hex.push_back(d[c & 15]); }
            out.push_back(hex);
        }
        std::cout << json{{"ok", true}, {"out", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
