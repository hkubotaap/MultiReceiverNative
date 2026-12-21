/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The recording policy of core/audio/recordings.py RecordingWorker._handle (the reference path, without the native control batch): which call a burst belongs to, when a call
// ends, which calls are rejected at the recording limit. Synchronous; the service runs it on a worker thread. The repair of secret calls is not handled yet; RALCWI calls decode themselves (set_ralcwi_models).
// Replayed against the Python (tests/test_audio_recording_native.py).
#pragma once
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "call_recording.hpp"
#include "recording_repair.hpp"

namespace t98 {
namespace audio {

// core/audio/call_boundary.ChangeConfirm: a changed value counts only when observed `required` times in a row
class ChangeConfirm {
public:
    bool observe(const std::pair<int, std::string>& key, const std::optional<nlohmann::ordered_json>& current, const std::optional<nlohmann::ordered_json>& value);
    bool deviating(const std::pair<int, std::string>& key) const { return pending_.count(key) > 0; }
    void reset(int channel);
private:
    std::map<std::pair<int, std::string>, std::pair<nlohmann::ordered_json, int>> pending_;
};

// core/audio/call_boundary.py: whether a burst's control data (CRC, parity, SACCH type) can be believed, and the user code it then carries
bool trusted_voice_control(const nlohmann::ordered_json& quality);
std::optional<long long> trusted_user_code(const nlohmann::ordered_json& quality, bool trusted);

struct RecordingItem {
    VoiceBurst packet;
    std::vector<std::int16_t> pcm;
    nlohmann::ordered_json options;
    double now = 0;
    long long key = 0;
    std::optional<long long> session_id;
    bool key_notice = false;   // not a burst: the secret service found `key` for (packet.channel_id, session_id)
};

class RecordingManager {
public:
    // `suffix`: the 12 hex digits of a recording's name (default: random); `on_error`: a recorder failure that did not stop the recording of later calls
    explicit RecordingManager(std::function<std::string()> suffix = {}, std::function<void(const std::string&)> on_error = {}, std::function<bool(const RepairJob&)> repair = {});
    ~RecordingManager();
    // the neural RALCWI session, shared with the live path (recordings of RALCWI calls decode the call themselves)
    void set_ralcwi_models(RalcwiModels* models) { ralcwi_models_ = models; }
    void handle(const RecordingItem& item);
    // RecordingWorker._note_key: a result belongs only to the secret session it was found for, also after the session's last burst
    void note_key(int channel, long long session_id, long long key);
    void expire(double now);   // calls idle for more than 2 s are closed
    void close_all();
    std::size_t open_calls() const { return sessions_.size(); }
    long long skipped_calls() const { return skipped_; }
    std::vector<std::pair<std::string, bool>> closed() const { return closed_; }   // (raw path, kept) of the calls closed so far

private:
    void close_session(int channel, std::unique_ptr<CallRecording> recording, bool discard = false);
    std::vector<std::pair<int, std::unique_ptr<CallRecording>>> sessions_;   // in the order the calls opened (as the Python dict)
    RalcwiModels* ralcwi_models_ = nullptr;
    // closed secret calls that wait for their key (RepairWait: by (channel, secret session), dropped after 120 s or beyond 256 sessions), and the repair thread
    struct Waiting { double at; RepairJob job; };
    struct WaitGroup { std::pair<int, long long> identity; std::vector<Waiting> jobs; };
    std::vector<WaitGroup> waiting_;
    RecordingRepairWorker repairs_;
    void route_repair(int channel, const CallRecording& recording);
    void expire_waiting();
    CallRecording* find(int channel) const;
    std::unique_ptr<CallRecording> take(int channel);
    std::map<int, std::pair<double, std::pair<std::string, std::optional<int>>>> rejected_;
    ChangeConfirm changes_;
    long long skipped_ = 0;
    std::function<std::string()> suffix_;
    std::function<void(const std::string&)> on_error_;
    std::vector<std::pair<std::string, bool>> closed_;
};

}  // namespace audio
}  // namespace t98
