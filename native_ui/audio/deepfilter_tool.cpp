/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_deepfilter: stdin {"dll", "model", "steps": [{"pcm": hex} | {"flush": true}]} -> {"out": [hex]}; one DeepFilter stream across the steps.
// tests/test_deepfilter_native.py compares it with core.audio.deepfilter.DeepFilter.
#include <iostream>
#include <iterator>

#include "deepfilter.hpp"
#include "json.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

namespace {
std::wstring wide(const std::string& s) { return std::wstring(s.begin(), s.end()); }
std::string hex_of(const std::string& bytes) {
    static const char* d = "0123456789abcdef";
    std::string hex;
    for (unsigned char c : bytes) { hex.push_back(d[c >> 4]); hex.push_back(d[c & 15]); }
    return hex;
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        DeepFilter filter(std::make_shared<DeepFilterModel>(wide(request["dll"].get<std::string>()), wide(request["model"].get<std::string>())));
        json out = json::array();
        for (const auto& step : request["steps"]) {
            if (step.value("flush", false)) { out.push_back(hex_of(filter.flush())); continue; }
            std::string pcm;
            const std::string text = step["pcm"];
            for (size_t i = 0; i + 1 < text.size(); i += 2) pcm.push_back(static_cast<char>(std::stoi(text.substr(i, 2), nullptr, 16)));
            out.push_back(hex_of(filter.process(pcm)));
        }
        std::cout << json{{"ok", true}, {"out", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
