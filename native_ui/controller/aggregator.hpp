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
// The controller's view of the receiver stack (the C++ twin of core/pipeline/stack_supervisor.StatusAggregator and
// core/pipeline/multi_stack_dashboard's ChannelView / ProcessView): status packets from the services are folded into
// the channel and process state the window shows. Plain C++17 + nlohmann/json, no Windows calls: it is replayed against
// the Python aggregator (tests/test_controller_aggregator.py).
#pragma once
#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {

enum StatusSource : std::uint16_t { SourceProtocol = 1, SourceAudio = 2, SourceLauncher = 3, SourceSecret = 4, SourceRf = 5 };

// One status packet as a service sends it (ipc/message_schema.StatusPacket): a 24-byte header, then JSON text.
struct StatusPacket {
    std::uint32_t sequence = 0;
    std::uint64_t monotonic_ns = 0;
    std::uint16_t source = 0;
    std::uint16_t channel_id = 0;
    std::string payload;
};

// false (with a reason in *error) when the bytes are not a status packet
bool decode_status_packet(const std::string& bytes, StatusPacket& out, std::string* error = nullptr);

// Every field is a JSON value: the services send what they like and the Python reference keeps it as it came.
struct ChannelView {
    int channel_id = 0;
    nlohmann::json rx_status = "CLOSE", protocol_status = "Waiting", audio_status = "Idle", secret_status = "Idle";
    nlohmann::json secret_key = 0, secret_cache_keys = nlohmann::json::array();
    nlohmann::json rf_debug = "", protocol_debug = "", audio_debug = "";
    nlohmann::json csm = nullptr, sacch = nullptr;
    double last_update = 0.0;
    nlohmann::json crc_percent = nullptr;
    bool playback_active = false;
    double playback_updated_at = 0.0;
    nlohmann::json signal_db = nullptr, reception_quality = nullptr;
};

struct ProcessView {
    std::string name, python_executable, script_name;
    std::optional<int> pid;
    std::string state = "STARTING";   // STARTING / RUNNING / STALLED (alive but silent) / EXITED
    nlohmann::json detail = "";
    double silent_seconds = 0.0;
};

class Aggregator {
public:
    // "now" arguments are the monotonic clock in seconds; "wall" is the wall clock (time.time()).
    std::map<int, ChannelView> channels;
    nlohmann::json hackrf_gain = nullptr, gain_state = nullptr, rf_network = nullptr, spectrum = nullptr, freq_error = nullptr,
                   iq_capture = nullptr;
    std::map<int, std::pair<long, nlohmann::json>> eye;   // channel index -> (serial, newest payload)
    long eye_serial = 0;
    std::vector<std::pair<nlohmann::json, nlohmann::ordered_json>> dqpsk;   // (frequency as first seen, state): insertion order
    std::map<int, double> unknown_signals;
    double unknown_signals_at = 0.0;
    std::map<std::string, std::pair<double, nlohmann::json>> timing;   // process name -> (received, stall_probe report)
    std::vector<ProcessView> process_views;

    void set_process_views(std::vector<ProcessView> views) { process_views = std::move(views); }
    // StatusAggregator.apply_packet: true when the state a window shows changed
    bool apply_packet(const StatusPacket& packet, double now, double wall);
    // StackSupervisor.poll's part for each packet: a service that reports is RUNNING. true when a view changed.
    bool note_report(std::uint16_t source);
    // the whole state as JSON (the replay tests compare it with the Python aggregator's)
    nlohmann::json dump() const;

private:
    ProcessView* process_by_name(const std::string& name);
    bool apply_status_payload(std::uint16_t source, int channel_id, const nlohmann::json& payload, double now, double wall);
    bool apply_service_payload(std::uint16_t source, const nlohmann::json& payload);
};

// the process name a status source stands for ("" when it has none)
std::string source_process_name(std::uint16_t source);

}  // namespace t98
