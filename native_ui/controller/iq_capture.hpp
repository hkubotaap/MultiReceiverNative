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
// 受信信号の記録 (stage 4h-2): the C++ twin of app/iq_capture.py and of the capture parts of core/ui/controller.py (_capture_seconds, _trigger_settings,
// _note_trigger_candidates, _check_iq_trigger, _capture_status, _capture_tick and the iq_capture / iq_capture_seconds / iq_trigger requests), with the
// conditional trigger of app/iq_trigger.py on the C notifier of native_ui/src/watch_logic.c. Replayed against a Python Controller
// (tests/test_controller_iq_capture.py).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "aggregator.hpp"
#include "json.hpp"
#include "preferences.hpp"
#include "watchers.hpp"

namespace t98 {

// What the controller knows that the capture needs
struct IqEnv {
    Preferences* preferences = nullptr;
    std::vector<std::pair<int, std::int64_t>> slot_frequency;    // the running raster
    std::map<int, std::string> labels;                           // channel_labels of the raster
    std::string data_dir;
    bool running = false;                                        // state == "running"
    bool session_ready = false;                                  // a stack runs and its configuration is known
    std::optional<double> rate;                                  // samples per second written (the channelizer input)
    bool iq_manual = true, iq_trigger = true;                    // the band's reception plan
    std::function<bool(const std::string& path, double seconds)> capture_iq;   // the backend's file sink
};

class IqCapture {
public:
    bool active = false;
    std::string text, trigger_last;   // the recording state, the line after it, the last triggered file
    bool trigger_dirty = false;       // the candidates listed on screen changed

    nlohmann::ordered_json status(const IqEnv& env) const;
    // iq_capture_seconds / iq_trigger / iq_capture; false when `action` is none of them. Throws std::runtime_error with the Python message.
    bool apply(const std::string& action, const nlohmann::json& request, const IqEnv& env, std::string& message);
    // Controller._check_iq_trigger: true when a capture was started
    bool check_trigger(const std::map<int, ChannelView>& channels, double now, const IqEnv& env);
    // Controller._capture_tick: the backend's {"iq_capture": ...} state; true when the status changed (message may be set)
    bool tick(const nlohmann::json& state, std::string& message);
    void reset() { active = false; text.clear(); }
    ~IqCapture();
    IqCapture();
    IqCapture(const IqCapture&) = delete;
    IqCapture& operator=(const IqCapture&) = delete;

    int seconds(const IqEnv& env) const;
    static std::string new_path(const std::string& data_dir, const std::string& tag);
    static int prune(const std::string& folder, int keep);

private:
    struct Settings { bool on; std::vector<std::int64_t> user_codes, frequencies; int keep; };
    Settings trigger_settings(const IqEnv& env) const;
    bool note_candidates(const std::map<int, ChannelView>& channels);
    std::vector<std::pair<std::int64_t, int>> seen_user_codes_;   // user code -> the slot it was last heard on (newest last)
    std::set<int> open_slots_;
    WlNotifier* notifier_;
};

}  // namespace t98
