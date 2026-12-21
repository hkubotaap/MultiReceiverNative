/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The packets the audio service reads and writes (ipc/message_schema.py): VoiceBurstPacket from the protocol service, SecretCrackResultPacket and
// SecretCrackRequestPacket with the secret service. All little-endian, no padding. Replayed against the Python (tests/test_audio_packets.py).
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace audio {

constexpr int kVoiceFormatRaw3600 = 1, kVoiceFormatAmbe2450 = 2;
constexpr int kBlockBytesRaw3600 = 9, kBlockBytesAmbe2450 = 7;
constexpr int kSecretBurstBytes = kBlockBytesAmbe2450 * 4;

struct VoiceBurst {
    std::uint32_t sequence = 0;
    std::uint16_t channel_id = 0;
    std::uint8_t call_stat = 0;
    std::uint16_t key_id = 0;
    std::uint32_t burst_index = 0;
    std::uint8_t payload_format = 0;
    std::string payload;                              // block_count * block size bytes
    std::optional<nlohmann::ordered_json> quality;    // the metadata of a MSG_TYPE_VOICE_QUALITY packet
};

struct SecretResult { std::uint32_t sequence = 0; std::uint16_t channel_id = 0, session_id = 0; std::uint32_t resolved_key = 0; std::uint8_t result_source = 0; };
struct SecretRequest { std::uint32_t sequence = 0; std::uint16_t channel_id = 0, session_id = 0; std::uint32_t current_key = 0; std::uint8_t burst_count = 0; std::string payload; };

// Each returns false with the Python's ValueError text in *error.
bool decode_voice_burst(const std::string& bytes, VoiceBurst& out, std::string* error);
bool encode_voice_burst(const VoiceBurst& packet, std::string& out, std::string* error);
bool decode_secret_result(const std::string& bytes, SecretResult& out, std::string* error);
bool encode_secret_result(const SecretResult& packet, std::string& out, std::string* error);
bool decode_secret_request(const std::string& bytes, SecretRequest& out, std::string* error);
bool encode_secret_request(const SecretRequest& packet, std::string& out, std::string* error);

}  // namespace audio
}  // namespace t98
