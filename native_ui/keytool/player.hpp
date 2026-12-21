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
// The recording tool's player: a saved recording is rendered through the live voice chain (OfflineRender) on a thread while a second thread plays what is ready through waveOut,
// so playback starts at once (key_tool.py: _play_key_live with the progressive player, SeekPlayer). Pause, stop, seek, volume; the spectrogram of the decoded part is built as it grows.
#pragma once
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"
#include "offline_render.hpp"

namespace t98 {
namespace keytool {

constexpr int kSpectrogramWidth = 1000, kSpectrogramHeight = 128;

// the pixels (RGBA, kSpectrogramWidth x kSpectrogramHeight) of the 0-8 kHz spectrogram; columns grow with the decoded audio
class Spectrogram {
public:
    Spectrogram();
    // rebuild the columns that the audio [0, decoded) covers when the whole recording is `total` samples long; returns how many columns are ready
    int update(const std::vector<std::int16_t>& pcm, std::size_t decoded, std::size_t total);
    const std::vector<std::uint32_t>& pixels() const { return pixels_; }
    int columns() const { return columns_; }
    void reset();
private:
    std::vector<std::uint32_t> pixels_;
    std::vector<float> window_;
    int columns_ = 0;
    std::size_t total_ = 0;
};

class Player {
public:
    struct Source {
        std::string raw, edu;            // edu may be ""
        long long key = 0;
        nlohmann::ordered_json options;
        bool use_header_secret = true;
        std::optional<bool> secret_override;   // the user says it is a secret call (a chosen key): the header's unknown / plain flag is not used
        bool normalize = true;           // the listening volume of the tool: fixed mode = the gain of the whole recording so far, with a short ramp
        nlohmann::ordered_json tuning;   // the tool's own listening tone values (listen_gain_db, listen_noise_percent, ... of listen_tuning)
        bool follow = false;             // with normalize: follow the level of the recording gently instead (ListeningAgc)
        std::string repo_root;           // the folder with python/ and vocoders/ (the RALCWI neural vocoder)
    };
    struct State {
        std::uint64_t generation = 0;    // the load these numbers belong to
        bool loaded = false, decoding = false, playing = false, finished = false;
        std::size_t decoded = 0, expected = 0, position = 0;   // samples at 48 kHz
        std::string error, note;
        int spectrogram_columns = 0;
    };
    Player();
    ~Player();
    Player(const Player&) = delete;
    Player& operator=(const Player&) = delete;

    void load(const Source& source, bool autoplay);
    void play();                         // from the position; from the start when it had finished
    void pause();
    void stop();                         // pause and back to the start
    void seek(double fraction);          // 0..1 of the recording
    void set_volume(float volume);       // 0..2
    void set_device(int device);         // waveOut device, -1 = the default
    State state() const;
    // a copy of the spectrogram pixels (so the window can upload them) and the columns they hold
    std::vector<std::uint32_t> spectrogram_pixels(int& columns) const;
    // the decoded audio before the listening volume and tone (48 kHz): what the AI enhancement starts from; empty while decoding
    std::vector<std::int16_t> raw_audio() const;
    // plays `raw48` (48 kHz) instead of a recording: the listening volume and tone of `settings` are applied to it as to a decoded recording
    void load_pcm(std::vector<std::int16_t> raw48, const Source& settings, const std::string& note, bool autoplay);
    // the decoded audio (a copy of [from, from + count))
    std::vector<std::int16_t> audio(std::size_t from, std::size_t count) const;

private:
    void decode(std::uint64_t generation, Source source);
    void output();
    std::size_t reported_position_locked() const;

    mutable std::mutex lock_;
    std::condition_variable wake_;
    std::vector<std::int16_t> pcm_;
    std::vector<std::int16_t> raw_pcm_;   // the same before the listening volume and tone
    Spectrogram spectrogram_;
    State state_;
    std::size_t position_ = 0;           // where playback starts from / the position when paused
    std::size_t written_ = 0;            // up to which sample the device has been given audio
    bool restart_device_ = false, stopping_ = false;
    float volume_ = 1.0f;
    int device_ = -1;
    std::thread decoder_, output_;
    std::unique_ptr<audio::RalcwiModels> ralcwi_models_;   // the neural vocoder, loaded on the first RALCWI recording
    std::atomic<std::uint64_t> latest_{0};
};

}  // namespace keytool
}  // namespace t98
