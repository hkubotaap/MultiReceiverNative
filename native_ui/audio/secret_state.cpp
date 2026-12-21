/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "secret_state.hpp"

namespace t98 {
namespace audio {

const char* secret_result_label(int source) {
    switch (source) {
        case kSecretResultNone: return "Search Miss";
        case kSecretResultCurrentKey: return "Current Key Verified";
        case kSecretResultGlobalCache: return "Global Cache Hit";
        case kSecretResultFullSearch: return "Full Search Hit";
    }
    return "Search Miss";
}

void SecretChannelState::start() {
    ++session_id;
    secret_active = true;
    pending_request = false;
    last_request_burst_index = -kSecretRecheckIntervalBursts;
    burst_window.clear();
}

void SecretChannelState::stop() {
    secret_active = false;
    pending_request = false;
    last_request_burst_index = -kSecretRecheckIntervalBursts;
    burst_window.clear();
}

void SecretChannelState::push(const std::string& payloads_2450) {
    burst_window.push_back(payloads_2450);
    while (burst_window.size() > static_cast<size_t>(kSecretMaxWindowBursts)) burst_window.pop_front();
}

std::optional<SecretRequest> SecretChannelState::request_due(const VoiceBurst& packet, std::uint32_t sequence) const {
    if (pending_request || burst_window.size() < static_cast<size_t>(kSecretMinWindowBursts)) return std::nullopt;
    size_t count;
    if (last_request_burst_index < 0) count = kSecretMinWindowBursts;
    else {
        const long long gap = static_cast<long long>(packet.burst_index) - last_request_burst_index;
        if (gap < kSecretRecheckIntervalBursts || burst_window.size() < static_cast<size_t>(kSecretMaxWindowBursts)) return std::nullopt;
        count = kSecretMaxWindowBursts;
    }
    SecretRequest request;
    request.sequence = sequence;
    request.channel_id = packet.channel_id;
    request.session_id = static_cast<std::uint16_t>(session_id);
    request.current_key = static_cast<std::uint32_t>(active_key);
    request.burst_count = static_cast<std::uint8_t>(count);
    for (size_t i = burst_window.size() - count; i < burst_window.size(); ++i) request.payload += burst_window[i];
    return request;
}

}  // namespace audio
}  // namespace t98
