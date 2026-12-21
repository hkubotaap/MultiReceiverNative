/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "voice_packets.hpp"

#include <cstring>

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
constexpr std::uint16_t kVersion = 1;
constexpr std::uint16_t kTypeVoice = 2, kTypeSecretRequest = 4, kTypeSecretResult = 5, kTypeVoiceQuality = 9;
constexpr std::size_t kVoiceHeader = 19, kSecretHeader = 16;
constexpr std::uint32_t kMaxSecretKey = (15u << 15) | 32767u;

std::uint16_t u16(const std::string& b, std::size_t at) { return static_cast<std::uint16_t>(static_cast<unsigned char>(b[at]) | static_cast<unsigned char>(b[at + 1]) << 8); }
std::uint32_t u32(const std::string& b, std::size_t at) { return static_cast<std::uint32_t>(u16(b, at)) | static_cast<std::uint32_t>(u16(b, at + 2)) << 16; }
void put16(std::string& b, std::uint32_t v) { b.push_back(static_cast<char>(v & 0xFF)); b.push_back(static_cast<char>((v >> 8) & 0xFF)); }
void put32(std::string& b, std::uint32_t v) { put16(b, v & 0xFFFF); put16(b, v >> 16); }

bool fail(std::string* error, const std::string& why) { if (error) *error = why; return false; }

int block_size(int format) { return format == kVoiceFormatRaw3600 ? kBlockBytesRaw3600 : format == kVoiceFormatAmbe2450 ? kBlockBytesAmbe2450 : 0; }

// secret_key._wire_key: pack_secret_key(series, code) (0 when the code is 0)
bool wire_key(int series, int code, std::uint32_t& key, std::string* error) {
    if (code > 32767) return fail(error, "Invalid secret code on wire");
    if (series < 0 || series > 15) return fail(error, "Series must be 0..15 and code 0..32767");
    key = code ? (static_cast<std::uint32_t>(series) << 15) | static_cast<std::uint32_t>(code) : 0;
    return true;
}

// secret_key.split_secret_key
bool valid_key(std::uint32_t key, std::string* error) {
    if (key > kMaxSecretKey || (key && !(key & 0x7FFF))) return fail(error, "Invalid secret key");
    return true;
}
}  // namespace

bool decode_voice_burst(const std::string& bytes, VoiceBurst& out, std::string* error) {
    if (bytes.size() < kVoiceHeader) return fail(error, "Voice burst packet is shorter than the header size.");
    const std::uint16_t version = u16(bytes, 0), type = u16(bytes, 2);
    if (version != kVersion) return fail(error, "Unsupported message version: " + std::to_string(version));
    if (type != kTypeVoice && type != kTypeVoiceQuality) return fail(error, "Unsupported message type: " + std::to_string(type));
    out = VoiceBurst();
    out.sequence = u32(bytes, 4);
    out.channel_id = u16(bytes, 8);
    out.call_stat = static_cast<std::uint8_t>(bytes[10]);
    out.key_id = u16(bytes, 11);
    out.burst_index = u32(bytes, 13);
    const int block_count = static_cast<unsigned char>(bytes[17]);
    out.payload_format = static_cast<std::uint8_t>(bytes[18]);
    std::string rest = bytes.substr(kVoiceHeader);
    if (type == kTypeVoiceQuality) {
        if (rest.size() < 2) return fail(error, "Missing voice quality length.");
        const std::size_t size = u16(rest, 0);
        if (size > 4096 || rest.size() < 2 + size) return fail(error, "Invalid voice quality length.");
        json quality = json::parse(rest.substr(2, size), nullptr, false);
        if (quality.is_discarded()) return fail(error, "Invalid voice quality JSON.");
        if (!quality.is_object()) return fail(error, "Voice quality must be an object.");
        out.quality = std::move(quality);
        rest = rest.substr(2 + size);
    }
    const int size = block_size(out.payload_format);
    if (!size) return fail(error, "Unsupported voice payload format: " + std::to_string(out.payload_format));
    if (static_cast<std::size_t>(block_count) * size != rest.size()) return fail(error, "Voice burst payload size mismatch.");
    out.payload = std::move(rest);
    return true;
}

bool encode_voice_burst(const VoiceBurst& p, std::string& out, std::string* error) {
    const int size = block_size(p.payload_format);
    if (!size) return fail(error, "Unsupported voice payload format: " + std::to_string(p.payload_format));
    if (p.payload.size() % size) return fail(error, "Voice burst payload size " + std::to_string(p.payload.size()) + " is not a multiple of " + std::to_string(size) + " bytes.");
    const std::size_t blocks = p.payload.size() / size;
    if (blocks > 0xFF) return fail(error, "Voice burst block count exceeds the header limit.");
    out.clear();
    put16(out, kVersion);
    put16(out, p.quality ? kTypeVoiceQuality : kTypeVoice);
    put32(out, p.sequence);
    put16(out, p.channel_id);
    out.push_back(static_cast<char>(p.call_stat));
    put16(out, p.key_id);
    put32(out, p.burst_index);
    out.push_back(static_cast<char>(blocks));
    out.push_back(static_cast<char>(p.payload_format));
    if (p.quality) {
        const std::string data = p.quality->dump(-1, ' ', false);   // separators (",", ":"), ensure_ascii=False
        if (data.size() > 4096) return fail(error, "Voice quality metadata is too large.");
        put16(out, static_cast<std::uint32_t>(data.size()));
        out += data;
    }
    out += p.payload;
    return true;
}

bool decode_secret_result(const std::string& bytes, SecretResult& out, std::string* error) {
    if (bytes.size() != kSecretHeader) return fail(error, "Secret crack result packet size mismatch.");
    const std::uint16_t version = u16(bytes, 0), type = u16(bytes, 2);
    if (version != kVersion) return fail(error, "Unsupported message version: " + std::to_string(version));
    if (type != kTypeSecretResult) return fail(error, "Unsupported message type: " + std::to_string(type));
    out = SecretResult();
    out.sequence = u32(bytes, 4);
    out.channel_id = u16(bytes, 8);
    out.session_id = u16(bytes, 10);
    const int code = u16(bytes, 12);
    out.result_source = static_cast<std::uint8_t>(bytes[14]);
    return wire_key(static_cast<unsigned char>(bytes[15]), code, out.resolved_key, error);
}

bool encode_secret_result(const SecretResult& p, std::string& out, std::string* error) {
    if (!valid_key(p.resolved_key, error)) return false;
    out.clear();
    put16(out, kVersion);
    put16(out, kTypeSecretResult);
    put32(out, p.sequence);
    put16(out, p.channel_id);
    put16(out, p.session_id);
    put16(out, p.resolved_key & 0x7FFF);
    out.push_back(static_cast<char>(p.result_source));
    out.push_back(static_cast<char>(p.resolved_key >> 15));
    return true;
}

bool decode_secret_request(const std::string& bytes, SecretRequest& out, std::string* error) {
    if (bytes.size() < kSecretHeader) return fail(error, "Secret crack request packet is shorter than the header size.");
    const std::uint16_t version = u16(bytes, 0), type = u16(bytes, 2);
    if (version != kVersion) return fail(error, "Unsupported message version: " + std::to_string(version));
    if (type != kTypeSecretRequest) return fail(error, "Unsupported message type: " + std::to_string(type));
    out = SecretRequest();
    out.sequence = u32(bytes, 4);
    out.channel_id = u16(bytes, 8);
    out.session_id = u16(bytes, 10);
    const int code = u16(bytes, 12);
    out.burst_count = static_cast<std::uint8_t>(bytes[14]);
    const int series = static_cast<unsigned char>(bytes[15]);
    out.payload = bytes.substr(kSecretHeader);
    if (out.payload.size() != static_cast<std::size_t>(out.burst_count) * kSecretBurstBytes) return fail(error, "Secret crack request payload size mismatch.");
    return wire_key(series, code, out.current_key, error);
}

bool encode_secret_request(const SecretRequest& p, std::string& out, std::string* error) {
    if (!valid_key(p.current_key, error)) return false;
    if (p.burst_count == 0) return fail(error, "Secret crack request burst count must be between 1 and 255.");
    if (p.payload.size() != static_cast<std::size_t>(p.burst_count) * kSecretBurstBytes)
        return fail(error, "Secret crack request payload size mismatch: expected " + std::to_string(p.burst_count * kSecretBurstBytes) + " bytes, got " + std::to_string(p.payload.size()) + " bytes.");
    out.clear();
    put16(out, kVersion);
    put16(out, kTypeSecretRequest);
    put32(out, p.sequence);
    put16(out, p.channel_id);
    put16(out, p.session_id);
    put16(out, p.current_key & 0x7FFF);
    out.push_back(static_cast<char>(p.burst_count));
    out.push_back(static_cast<char>(p.current_key >> 15));
    out += p.payload;
    return true;
}

}  // namespace audio
}  // namespace t98
