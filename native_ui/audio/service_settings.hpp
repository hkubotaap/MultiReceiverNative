/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The audio service's view of audio_settings.json and manual_keys.csv (core/audio/recordings.py: AudioSettings, load_keys). Read every 0.5 s; a value of the wrong kind
// leaves the previous one. Replayed against the Python (tests/test_audio_settings_native.py).
#pragma once
#include <map>
#include <string>

#include "json.hpp"

namespace t98 {
namespace audio {

struct ManualKeys { std::map<std::string, int> by_csm, by_frequency, by_user; };

// load_keys: rows "csm,frequency,key[,user]" (csv.reader, utf-8-sig); a row without a valid positive key is skipped
ManualKeys load_keys(const std::string& path);

class ServiceSettings {
public:
    // `record_dir`: the --record-dir argument ("" none); `repo_root`: the app folder (data_dir and relative paths resolve against its parent)
    ServiceSettings(const std::string& path, const std::string& record_dir, const std::string& repo_root);
    // the values after reading the file when it is due (every 0.5 s of `now`); sets are sorted arrays
    const nlohmann::ordered_json& poll(double now);
    const nlohmann::ordered_json& values() const { return values_; }
    const ManualKeys& keys() const { return keys_; }
    const std::string& app_root() const { return repo_root_; }   // the app folder
    // key_for(packet): the manual key of a call by its CSM, user code (only from a trusted control frame) or frequency, 0 for none
    int key_for(const nlohmann::ordered_json& quality, int channel_id) const;

private:
    void read_file();
    std::string path_, repo_root_;
    nlohmann::ordered_json values_;
    double next_check_ = 0;
    ManualKeys keys_;
};

}  // namespace audio
}  // namespace t98
