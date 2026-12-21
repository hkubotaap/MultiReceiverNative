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
// audio_settings.json for the controller: the C++ twin of core.ui.audio_settings.AudioSettingsFile (the same file the audio service
// re-reads every 0.5 s; keys this code does not own stay as they are, in their order), with core.audio.recordings.channel_frequencies,
// core.rf.reception_plan.channel_codecs, core.audio.channel_roles and core.audio.data_paths. Compared by test_controller_audio_settings.py.
#pragma once
#include <cstdint>
#include <set>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {

using OrderedJson = nlohmann::ordered_json;

// data_paths.restore_data_dir(value, repo_root, mode) as a Windows path text; throws std::runtime_error (ValueError)
std::string restore_data_dir(const std::string& value, const std::string& repo_root, const std::string& mode);
std::string resolve_data_dir(const std::string& value, const std::string& repo_root);
// data_paths.data_dir_setting: ".\rel" inside the distribution, the full path outside it
std::string data_dir_setting(const std::string& directory, const std::string& repo_root);

// excluded_frequencies: a sorted list of positive rounded Hz from a persisted list (anything else: empty)
std::vector<std::int64_t> excluded_frequencies(const OrderedJson& value);

class AudioSettingsFile {
public:
    // record_dir / record_dir_mode: the controller's preferences of those names ("data", "")
    AudioSettingsFile(const std::string& repo_root, const std::string& record_dir, const std::string& record_dir_mode, const std::string& path = "");

    const std::string& path() const { return path_; }
    const std::string& data_dir() const { return data_dir_; }
    void set_data_dir(const std::string& directory) { data_dir_ = directory; }
    const OrderedJson& values() const { return values_; }
    int volume() const;           // percent, 0..200
    bool voice_output() const;
    std::set<std::int64_t> role(const std::string& name) const;   // exclude / mute / solo / priority / notify

    void reload();
    void update(const OrderedJson& changes, const std::vector<std::string>& remove = {});   // throws on a failed write
    bool set_role(const std::vector<std::int64_t>& frequencies, const std::string& role, bool enabled);
    void clear_role(const std::string& role);
    // frequencies and channel_codecs of the raster the profile and band start (no CLI overrides: see start_args)
    void configure_backend(const std::string& profile, const std::string& band, const std::string& custom_bands);
    std::vector<std::string> service_args() const { return {"--audio-settings", path_, "--record-dir", data_dir_}; }

private:
    OrderedJson read_file() const;
    std::string path_, data_dir_;
    OrderedJson values_ = OrderedJson::object();
};

}  // namespace t98
