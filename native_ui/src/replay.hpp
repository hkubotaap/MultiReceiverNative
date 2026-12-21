/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include <cstdint>
#include <filesystem>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace t98 {
enum Mode : uint8_t { Idle, Open, Voice, Data, Control, Key, Unknown, Muted, Dqpsk, Pending, Replaying, Mismatch, Excluded };
struct Channel { uint16_t slot, number; std::string group; double frequency; };
struct Cell {
    bool receiving, playing;
    uint8_t mode, flags;
    float crc;
    uint16_t user, maker;
    std::string csm;
    bool has_details=false;
    double age=0;
    std::string protocol, audio, secret, sacch;
};
struct Frame { double seconds; std::vector<Cell> cells; std::vector<float> spectrum; };
class Replay {
public:
    explicit Replay(const std::filesystem::path& path);
    explicit Replay(std::vector<uint8_t> bytes);
    Frame frame(size_t index) const;
    size_t count() const { return offsets_.size(); }
    const std::vector<Channel>& channels() const { return channels_; }
    double center() const { return center_; }
    double rate() const { return rate_; }
    double time(size_t index) const;
private:
    void parse();
    std::vector<uint8_t> bytes_;
    std::vector<size_t> offsets_;
    std::vector<Channel> channels_;
    uint32_t bins_ = 0;
    uint16_t version_=1;
    double center_ = 0, rate_ = 0;
};
uint32_t accent(const Cell& cell);
struct CardAppearance {
    const char* badge;
    unsigned layout;
    uint32_t color;
    bool live, crc_visible;
};
CardAppearance card_appearance(const Cell& cell);
struct CardGrid { int per_row, left; };
CardGrid card_grid(int available_width);
// Which channels the Qt main window shows as cards: receiving ones, plus those that ended within
// RECENT_CHANNEL_SECONDS (kept with their last receiving state), each in a stable honeycomb slot.
struct CardTracker {
    static constexpr double recent_seconds = 10.0;
    std::vector<int> active;
    std::vector<Cell> previous;
    std::map<int, std::pair<double, Cell>> recent;   // index -> (expires at, last receiving state)
    std::map<int, int> slots;
    void update(const std::vector<Cell>& cells, double now);
    void reset();
    bool ended(int index) const;
    int recent_count() const;
    // HoneycombSlots.update: tiles keep their slot; new ones take the lowest free slot.
    void place(const std::set<int>& visible);
};
} // namespace t98
