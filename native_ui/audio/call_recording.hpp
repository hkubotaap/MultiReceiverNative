/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// One call's recording files (core/audio/recordings.py CallRecording, AMBE+2 and TOKUDER calls): raw/<day>/<base>.t98raw, edu/<day>/<base>.jsonl and
// rec/<day>/<base>_live.wav, written with the C file / WAV / keep / finalize functions the Python writes through, so the files are the same bytes.
// A call that must pass a minimum length or CRC rate is written to <data>/.pending/<base> first. Replayed against the Python (tests/test_audio_recording_native.py).
#pragma once
#include <cstdint>
#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"
#include "ralcwi_playback.hpp"
#include "voice_packets.hpp"

namespace t98 {
namespace audio {

// json.dumps(value, ensure_ascii=False) (separators ", " and ": ")
std::string py_dumps(const nlohmann::ordered_json& value);

// valid_secret_key: the key is within the secret key range and splits into a series and a code
bool valid_secret_key(long long key);

struct RecordingPolicy {
    double min_duration_seconds = 0;   // minimum_recording_seconds (already normalised)
    int min_crc_percent = 0;
    bool record_frame_bits = false;
    // RALCWI calls (CallRecording's ralcwi_decode / ralcwi_audio): with ralcwi_decode the recording decodes the call itself (its own
    // neural session state) and writes the _live.wav; without it there is no WAV. The test synthesis (ralcwi_audio) is not in C++.
    bool ralcwi_decode = false;
    bool ralcwi_audio = false;
    RalcwiModels* ralcwi_models = nullptr;
};

class CallRecording {
public:
    // `id_suffix`: the 12 hex digits uuid4 gives the file name (a parameter so that a test can fix it). Throws std::runtime_error when a file cannot be created.
    CallRecording(const std::string& data_dir, const VoiceBurst& first, long long frequency, double now, const RecordingPolicy& policy, const std::string& id_suffix);
    ~CallRecording();
    CallRecording(const CallRecording&) = delete;
    CallRecording& operator=(const CallRecording&) = delete;

    void write(const VoiceBurst& packet, const std::vector<std::int16_t>& pcm, double now, long long key = 0, std::optional<long long> session_id = std::nullopt,
               const nlohmann::ordered_json* options = nullptr, bool control_confirmed = true);
    void close(bool discard = false);

    bool kept() const { return kept_; }
    bool closed() const { return closed_; }
    long long frames() const { return frames_; }
    long long samples_written() const { return samples_written_; }
    double last_at() const { return last_at_; }
    const std::filesystem::path& raw_path() const { return path_; }
    const std::filesystem::path& edu_path() const { return edu_path_; }
    const std::filesystem::path& wav_path() const { return wav_path_; }
    std::optional<long long> user_code() const { return user_code_; }
    long long decryption_key() const { return decryption_key_; }
    void set_decryption_key(long long key) { decryption_key_ = key; }
    bool key_waited() const { return key_waited_; }                                 // a burst waited for its key ("Key required" / "Call state pending")
    const nlohmann::ordered_json& repair_options() const { return repair_options_; }   // the settings of the call's first burst
    const std::string& voice_codec() const { return voice_codec_; }
    int call_flag() const { return header_[48]; }                                   // 0 none, 1 plain, 2 secret
    std::string csm_bytes() const;                                                  // header[32:48] without the trailing NULs
    const std::filesystem::path& data_dir() const { return root_; }
    long long frequency() const { return frequency_; }
    std::optional<long long> secret_session() const { return secret_session_id_; }

private:
    struct Impl;
    Impl* impl_;
    std::filesystem::path root_, pending_dir_, path_, edu_path_, wav_path_;
    std::filesystem::path final_paths_[3];
    std::string voice_codec_;
    long long minimum_samples_ = 0, samples_written_ = 0, frames_ = 0, crc_ok_frames_ = 0, frequency_ = 0, decryption_key_ = 0;
    int min_crc_percent_ = 0;
    bool record_frame_bits_ = false, closed_ = false, kept_ = false, first_row_ = true, key_waited_ = false;
    double started_ = 0, last_at_ = 0;
    std::optional<long long> user_code_, secret_session_id_;
    std::vector<std::filesystem::path> created_;
    nlohmann::ordered_json repair_options_ = nlohmann::ordered_json::object();
    std::vector<nlohmann::ordered_json> sync_first_, sync_later_;
    unsigned char header_[52];
    std::unique_ptr<RalcwiCallPlayback> ralcwi_;      // the recording's own decoder (ralcwi_decode)
    std::string ralcwi_error_;                        // why a requested test synthesis is missing
    bool has_wav_ = true;
    nlohmann::ordered_json note_sync(const nlohmann::ordered_json& entries);
    void write_sync_summary();
};

}  // namespace audio
}  // namespace t98
