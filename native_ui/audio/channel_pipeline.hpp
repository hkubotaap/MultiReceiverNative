/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The plain AMBE+2 path of std_t98_multi_audio_service.main()'s voice loop: which burst belongs to which call, when a decoder is opened again, the decode, the recording
// hand-off, the lost-burst fill, the 8 -> 48 kHz interpolation, the mixer and the channel status. Calls the C core does not take (RALCWI, TOKUDER, other codecs) and the
// speaker replay of secret calls are muted and reported as such (the later steps of AUDIO_SERVICE_PLAN.md). RALCWI plays through the neural vocoder (ralcwi_playback).
#pragma once
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <set>

#include "ambe_call.hpp"
#include "call_audio.hpp"
#include "live_mixer.hpp"
#include "ralcwi_playback.hpp"
#include "recording_manager.hpp"
#include "secret_replay.hpp"
#include "secret_state.hpp"
#include "service_settings.hpp"
#include "tokuder_live.hpp"

namespace t98 {
namespace audio {

struct ChannelPipelineSinks {
    std::function<void(const RecordingItem&)> record;
    std::function<void(int channel, const nlohmann::ordered_json& payload)> status;   // channel_state events
    std::function<bool(const SecretRequest&)> secret_request;                          // a key search for the secret service (false: not sent)
    std::function<void(int channel, long long session_id, long long key)> note_key;    // a key the secret service found, for the recordings
    // the health log (AudioOutputWorker.note_arrival / note_delivery): a burst arrived (in_buffer: audio already queued; rf_gap: seconds since the previous burst by the RF backend's frame times), and how late the RF backend's burst was delivered
    std::function<void(int channel, long long missed, bool in_buffer, std::optional<double> rf_gap)> arrival;
    std::function<void(double seconds)> delivery;
};

class ChannelPipeline {
public:
    ChannelPipeline(LiveMixer& mixer, const ServiceSettings& settings, ChannelPipelineSinks sinks);
    // one voice packet (the options are the settings values at `now`)
    void burst(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
    RalcwiModels& ralcwi_models() { return ralcwi_models_; }
    // a key search result of the secret service
    void secret_result(const SecretResult& result);
    // the part of the loop's end of turn that closes idle calls
    void idle(double now);

private:
    struct Call {
        std::unique_ptr<AmbeCall> decoder;
        Upsampler upsampler;
        double last_burst = 0;
        std::string station;
        std::optional<long long> user;
    };
    bool gate_recovered(VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
    void publish_every_second(int channel, double now, const nlohmann::ordered_json& payload);
    void unsupported(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now, const std::string& reason);
    LiveMixer& mixer_;
    const ServiceSettings& settings_;
    ChannelPipelineSinks sinks_;
    std::map<int, Call> calls_;
    ChangeConfirm changes_;
    std::map<int, std::pair<long long, double>> unplayed_;
    std::map<int, double> last_publish_;
    RalcwiModels ralcwi_models_;
    RalcwiLive ralcwi_;
    LiveTokuder tokuder_;
    std::map<int, Upsampler> ralcwi_upsamplers_;
    std::map<int, SecretChannelState> secret_states_;
    std::map<int, std::shared_ptr<SecretReplayCall>> secret_replays_;                              // each channel's call history for the speaker
    std::map<std::pair<int, long long>, std::shared_ptr<SecretReplayCall>> replay_sessions_;       // by (channel, secret session), for the key results
    std::uint32_t secret_sequence_ = 0;
    void tokuder_burst(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
    void ralcwi_burst(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
};

}  // namespace audio
}  // namespace t98
