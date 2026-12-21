/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The secret-key search bookkeeping of std_t98_multi_audio_service.py (SecretChannelState, _start_secret_session, _stop_secret_session,
// _maybe_send_secret_request): one channel's secret session, its window of recent bursts, and when a key request to the secret service is due.
#pragma once
#include <cstdint>
#include <deque>
#include <optional>
#include <string>

#include "voice_packets.hpp"

namespace t98 {
namespace audio {

constexpr int kSecretMinWindowBursts = 5, kSecretMaxWindowBursts = 10, kSecretRecheckIntervalBursts = 10;

// SecretResult.result_source
constexpr int kSecretResultNone = 0, kSecretResultCurrentKey = 1, kSecretResultGlobalCache = 2, kSecretResultFullSearch = 3;
const char* secret_result_label(int source);   // "Search Miss", "Current Key Verified", "Global Cache Hit", "Full Search Hit"

struct SecretChannelState {
    long long session_id = 0;
    bool secret_active = false;
    long long active_key = 0;
    bool pending_request = false;
    long long last_request_burst_index = -kSecretRecheckIntervalBursts;
    std::deque<std::string> burst_window;   // the 28-byte 2450 payloads of recent good bursts, at most kSecretMaxWindowBursts

    void start();   // _start_secret_session
    void stop();    // _stop_secret_session
    void push(const std::string& payloads_2450);
    // _maybe_send_secret_request without the sending: the request that is due now (nullopt: none)
    std::optional<SecretRequest> request_due(const VoiceBurst& packet, std::uint32_t sequence) const;
    void sent(const VoiceBurst& packet) { pending_request = true; last_request_burst_index = packet.burst_index; }
};

}  // namespace audio
}  // namespace t98
