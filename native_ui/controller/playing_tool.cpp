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
// controller_playing: stdin {custom_bands, slot_frequency: [[slot, hz]...], channels: [{slot, number, group, frequency}...],
// steps: [{now, cells: [{receiving, playing}...], spectrum: {...}|null}...]} -> {labels: {slot: label}, steps: [{changed, items}...]}.
// tests/test_controller_playing.py compares it with Controller._playing_tick of the Python controller.
#include <iostream>
#include <iterator>

#include "playing_levels.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const auto bands = load_bands(request.value("custom_bands", ""));
        std::vector<std::pair<int, std::int64_t>> slot_frequency;
        for (const auto& pair : request["slot_frequency"]) slot_frequency.emplace_back(pair[0].get<int>(), pair[1].get<std::int64_t>());
        std::vector<DisplayChannel> channels;
        for (const auto& c : request["channels"]) channels.push_back({c["slot"].get<int>(), c["number"].get<int>(), c["group"].get<std::string>(), c["frequency"].get<double>()});
        const auto labels = channel_labels(bands, slot_frequency);
        PlayingLevels playing;
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            std::vector<DisplayCell> cells;
            for (const auto& c : step["cells"]) {
                DisplayCell cell;
                cell.receiving = c["receiving"].get<bool>();
                cell.playing = c["playing"].get<bool>();
                cells.push_back(cell);
            }
            const bool changed = playing.tick(channels, cells, nlohmann::json::parse(step["spectrum"].dump()), labels, step["now"].get<double>());
            steps.push_back({{"changed", changed}, {"items", playing.items()}});
        }
        json out_labels = json::object();
        for (const auto& [slot, label] : labels) out_labels[std::to_string(slot)] = label;
        std::cout << json{{"ok", true}, {"labels", out_labels}, {"steps", steps}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
