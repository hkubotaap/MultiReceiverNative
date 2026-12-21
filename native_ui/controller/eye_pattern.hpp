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
// アイパターン (stage 4h-3): the C++ twin of the eye pattern parts of core/ui/controller.py (_eye_labels, _eye_selection, _eye_status, _eye_tick and the eye
// request) with core.rf.eye_pattern.decode_payload. Replayed against a Python Controller (tests/test_controller_eye.py).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"
#include "preferences.hpp"

namespace t98 {

struct EyeEnv {
    Preferences* preferences = nullptr;
    std::vector<std::pair<int, std::int64_t>> raster;      // the cards' channels: slot -> frequency (Hz, rounded)
    std::map<int, std::string> labels;                      // channel_labels of the raster
    std::string state;                                      // the controller state ("running", ...)
    std::vector<std::pair<int, bool>> receiving;            // (slot, receiving) of the newest frame
    bool has_supervisor = false;
    std::function<bool(const std::vector<double>& channels, bool include_idle)> set_eye_channels;
};

class EyePattern {
public:
    bool open = false;

    nlohmann::ordered_json status(const EyeEnv& env) const;
    // the eye request; throws std::runtime_error with the Python message. May send the wanted channels (tick).
    void apply(const nlohmann::json& request, const EyeEnv& env, const std::map<int, std::pair<long, nlohmann::json>>& eyes, std::string* packet_body);
    // Controller._eye_tick: tell the backend the wanted channels, relay new eyes and the receiving channels; the body of a kind-3 packet, or none
    std::optional<std::string> tick(const EyeEnv& env, const std::map<int, std::pair<long, nlohmann::json>>& eyes);
    void session_started();   // a new backend draws nothing until told

private:
    std::string source(const EyeEnv& env) const;
    std::vector<int> selection(const EyeEnv& env) const;
    nlohmann::json preference(const EyeEnv& env, const std::string& key) const;
    std::string raster_key(const EyeEnv& env) const;
    std::map<int, std::pair<std::string, std::int64_t>> eye_labels(const EyeEnv& env) const;
    bool pending_ = false;
    std::map<int, long> seen_;
    std::optional<std::vector<int>> calls_;
};

}  // namespace t98
