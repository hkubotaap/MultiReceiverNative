/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The live RALCWI path of the audio service: core/audio/ralcwi_receiver.LiveRalcwi (the call's life) around
// core/audio/voice_playback.VoicePlayback._decode_ralcwi (privacy and data boundaries, the decoder, the speech AGC),
// with the neural vocoder v6 of ralcwi_neural_call (the test synthesis is not in C++ yet).
#pragma once
#include <atomic>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"
#include "ralcwi_front.hpp"
#include "ralcwi_layout.hpp"
#include "ralcwi_neural.hpp"
#include "ralcwi_neural_call.hpp"
#include "speech_agc.hpp"
#include "voice_packets.hpp"

namespace t98 {
namespace audio {

// The onnxruntime session, the layout and the corrector, shared by all calls. Loading takes a while, so it runs in a thread that
// start() launches on the first RALCWI packet (as neural_ralcwi.live_worker_ready starts the worker); until then there is no decoder.
class RalcwiModels {
public:
    enum class State { Idle, Loading, Ready, Failed };
    // repo_root: the folder with python/ and vocoders/. The files: python/Lib/site-packages/onnxruntime/capi/onnxruntime.dll and
    // vocoders/ralcwi_ai/tmp/wave_release_ja_v6/{ralcwi_packet.onnx, ralcwi_layout.json} (app/tools/export_ralcwi_onnx.py);
    // STD_T98_ONNXRUNTIME_DLL and STD_T98_RALCWI_ONNX_DIR override them.
    explicit RalcwiModels(const std::string& repo_root);
    ~RalcwiModels();
    void start();
    State state() const { return state_; }
    std::string error() const;
    const NeuralVocoder& vocoder() const { return *vocoder_; }
    const RalcwiLayout& layout() const { return *layout_; }
    const RalcwiCorrector& corrector() const { return *corrector_; }

private:
    void load();
    std::string root_;
    std::atomic<State> state_{State::Idle};
    mutable std::mutex mutex_;
    std::string error_;
    std::thread thread_;
    std::unique_ptr<NeuralVocoder> vocoder_;
    std::unique_ptr<RalcwiLayout> layout_;
    std::unique_ptr<RalcwiCorrector> corrector_;
};

struct RalcwiOutput {
    std::vector<std::int16_t> pcm;          // 8 kHz
    std::string reason;                     // the channel's audio_status
    std::vector<std::string> actions;       // the four 20 ms actions of the packet (the recording's playback actions)
    bool new_call = false;                  // this packet started a call (its 8 -> 48 kHz converter starts again)
    nlohmann::ordered_json metadata;        // VoicePlayback.ralcwi_metadata after this packet
};

// One VoicePlayback's RALCWI side (_decode_ralcwi): a call's secret state, boundaries, decoder and AGC. The live path keeps one per call
// (RalcwiLive); every recording keeps its own, as CallRecording's VoicePlayback.
class RalcwiCallPlayback {
public:
    explicit RalcwiCallPlayback(RalcwiModels* models) : models_(models) {}
    RalcwiOutput decode(const VoiceBurst& packet, const nlohmann::ordered_json& options);
    std::optional<bool> secret() const { return secret_; }

private:
    RalcwiModels* models_;
    std::optional<bool> secret_;
    bool secondary_secret_ = false;
    std::unique_ptr<RalcwiLiveCall> decoder_;
    SpeechAgc agc_{1.0};
    int seen_ = 0;
};

class RalcwiLive {
public:
    explicit RalcwiLive(RalcwiModels& models) : models_(models) {}
    RalcwiOutput feed(const VoiceBurst& packet, const nlohmann::ordered_json& options, double now);
    void forget(int channel) { calls_.erase(channel); }
    void clear() { calls_.clear(); }
    // LiveRalcwi.idle: ends calls silent for 2 s (the neural decoder holds nothing to flush).
    void idle(double now);
    bool has_call(int channel) const { return calls_.count(channel) != 0; }

private:
    struct Call {
        explicit Call(RalcwiModels& models) : playback(&models) {}
        RalcwiCallPlayback playback;
        std::string station;
        double last_seen = 0;
    };
    RalcwiModels& models_;
    std::map<int, Call> calls_;
};

}  // namespace audio
}  // namespace t98
