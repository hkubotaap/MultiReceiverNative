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
// The display frame the window shows (the C++ twin of core/ui/replay.py cell_from_channel / frame_from_aggregator and
// core/ui/controller.py encode_snapshot): the aggregated channel state becomes one cell per channel, the published spectrum
// a dB array, and both are packed into the v3 display trace the window reads. Replayed against the Python bytes
// (tests/test_controller_frames.py).
#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "aggregator.hpp"

namespace t98 {

enum CellMode : std::uint8_t { Idle = 0, Open, Voice, Data, Control, Key, Unknown, Muted, Dqpsk, Pending, Replaying, Mismatch, Excluded };

struct DisplayChannel {
    int slot = 0, number = 0;
    std::string group;
    double frequency = 0.0;
};

struct DisplayDetails {
    std::string protocol, audio, secret, sacch;
    double age = 0.0;
};

struct DisplayCell {
    bool receiving = false, playing = false;
    std::uint8_t mode = Idle;
    bool encrypted = false;
    float crc = -1.0f;
    std::uint16_t user = 65535, maker = 65535;
    std::string csm;
    std::optional<DisplayDetails> details;
};

struct DisplayFrame {
    double seconds = 0.0;
    std::vector<DisplayCell> cells;
    std::vector<float> spectrum;
    double center = 0.0, rate = 0.0;
};

// cell_from_channel; nothing when a field cannot be shown (the Python raises)
std::optional<DisplayCell> cell_from_channel(const ChannelView& channel, double now, double wall_now, bool call_stat_verified);

// core.rf.spectrum.decode: the dB array, centre and rate of a published spectrum state
bool decode_spectrum(const nlohmann::json& state, std::vector<float>& db, double& center, double& rate);

// frame_from_aggregator; nothing without a spectrum unless no_spectrum (centre, rate) is given
std::optional<DisplayFrame> frame_from_aggregator(const Aggregator& aggregator, const std::vector<DisplayChannel>& channels,
                                                  double seconds, double now, double wall_now, bool call_stat_verified,
                                                  const std::optional<std::pair<double, double>>& no_spectrum = std::nullopt);

// encode_snapshot: the v3 display trace of one frame; nothing when the Python would raise
std::optional<std::string> encode_snapshot(const std::vector<DisplayChannel>& channels, const DisplayFrame& frame);

// The channels of an encoded snapshot's header (to replay a recording that has no channel list of its own)
bool read_snapshot_channels(const std::string& snapshot, std::vector<DisplayChannel>& channels, double& center, double& rate);

// where the age field of each cell's detail record sits in an encoded snapshot (it is a wall-clock difference)
std::vector<std::size_t> snapshot_age_offsets(std::size_t channel_count);

}  // namespace t98
