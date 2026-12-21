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
// core/audio/offline_render.py in C++ (the AMBE+2 path): a saved recording rendered through the live voice chain, as the audio service plays it: the packet of each frame from its edu
// row, the recovered-burst gate, the lost-frame fill, the C playback core and the 8 -> 48 kHz interpolation. Replayed against the Python (tests/test_keytool_render_native.py).
// A recording the C core does not take (RALCWI, TOKUDER, odd metadata) is reported, not handed to a slower path; RALCWI plays through the neural vocoder in a later step.
#pragma once
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "ambe_call.hpp"
#include "call_audio.hpp"
#include "ralcwi_playback.hpp"
#include "json.hpp"

namespace t98 {
namespace keytool {

struct RawRecording {
    long long frequency = 0;
    std::string csm;
    std::optional<bool> secret;                 // the v03 header: True secret / False plain / None unknown
    std::string codec = "ambe2";                // "ambe2", "ralcwi", "tokuder" or "unknown"
    int blocks_per_frame = 4;
    std::vector<std::string> frames;            // 36 bytes each (four 9-byte blocks)
    std::string error;                          // why the file does not read ("" when it does)
};
RawRecording read_raw(const std::string& path);   // post_decode.read_raw / recording_io.read_raw

// load_edu_rows: the rows of the recorded (F = 1) frames in raw order; nullopt when the file does not open
std::optional<std::vector<nlohmann::ordered_json>> load_edu_rows(const std::string& path);
long long max_frames(std::size_t frames, const std::optional<std::vector<nlohmann::ordered_json>>& rows);

struct Piece { std::vector<std::int16_t> pcm8, pcm48; };

class OfflineRender {
public:
    // rows: the edu rows, used only when they are 1:1 with the frames. `secret`: the header's flag, as the Python passes it
    // models: the RALCWI neural vocoder, needed (and ready) when `ralcwi` is true; the recording is then decoded as RALCWI
    OfflineRender(std::vector<std::string> frames, std::optional<std::vector<nlohmann::ordered_json>> rows, long long key, nlohmann::ordered_json options, std::optional<bool> secret, audio::RalcwiModels* models = nullptr, bool ralcwi = false);
    // the next piece of about `frames` frames (the pieces joined are the whole render); false at the end. `error` says why a frame the core does not take stopped it.
    bool next(std::size_t frames, Piece& out, std::string* error);
    std::size_t index() const { return index_; }
private:
    std::vector<std::string> frames_;
    std::optional<std::vector<nlohmann::ordered_json>> rows_;
    long long key_;
    nlohmann::ordered_json options_;
    std::optional<bool> secret_;
    audio::AmbeCall decoder_{3.2};
    std::unique_ptr<audio::RalcwiCallPlayback> ralcwi_;
    audio::Upsampler upsampler_;
    std::size_t index_ = 0;
    std::pair<long long, double> unplayed_{0, 0};   // the dropped recovered bursts (slots, time of the last)
    bool has_unplayed_ = false;
    bool finished_ = false;
};

}  // namespace keytool
}  // namespace t98
