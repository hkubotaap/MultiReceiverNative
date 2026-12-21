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
// controller_replay <recording> [--every N]: feeds the service status packets of a controller stream recording
// (core/pipeline/stream_recorder.py) to the C++ aggregator at their recorded times and prints, as JSON, whether each
// packet changed the state and the state itself at every N-th packet and at the end. tests/test_controller_aggregator.py
// compares it with the same replay through the Python aggregator.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>

#include "aggregator.hpp"
#include "frame.hpp"

namespace {
constexpr double kWallBase = 1.7e9;   // the wall clock of a replay: this plus the recorded seconds

std::string base64_encode(const std::string& in) {
    static const char* alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    std::size_t i = 0;
    for (; i + 2 < in.size(); i += 3) {
        const unsigned v = (static_cast<unsigned char>(in[i]) << 16) | (static_cast<unsigned char>(in[i + 1]) << 8) | static_cast<unsigned char>(in[i + 2]);
        out += alphabet[v >> 18]; out += alphabet[(v >> 12) & 63]; out += alphabet[(v >> 6) & 63]; out += alphabet[v & 63];
    }
    if (i + 1 == in.size()) {
        const unsigned v = static_cast<unsigned char>(in[i]) << 16;
        out += alphabet[v >> 18]; out += alphabet[(v >> 12) & 63]; out += "==";
    } else if (i + 2 == in.size()) {
        const unsigned v = (static_cast<unsigned char>(in[i]) << 16) | (static_cast<unsigned char>(in[i + 1]) << 8);
        out += alphabet[v >> 18]; out += alphabet[(v >> 12) & 63]; out += alphabet[(v >> 6) & 63]; out += '=';
    }
    return out;
}
}

int main(int argc, char** argv) {
    if (argc < 2) { std::fprintf(stderr, "usage: controller_replay <recording> [--every N]\n"); return 2; }
    int every = 0;
    bool frames = false, verified = true;
    std::string final_frame_spec;
    for (int i = 2; i < argc; ++i) {
        if (i + 1 < argc && !std::strcmp(argv[i], "--every")) every = std::atoi(argv[i + 1]);
        if (!std::strcmp(argv[i], "--frames")) frames = true;
        if (i + 1 < argc && !std::strcmp(argv[i], "--final-frame")) final_frame_spec = argv[i + 1];
        if (i + 1 < argc && !std::strcmp(argv[i], "--call-stat-verified")) verified = std::atoi(argv[i + 1]) != 0;
    }
    nlohmann::json frame_report = {{"frames", 0}, {"idle", 0}, {"matched", 0}, {"mismatches", nlohmann::json::array()}};
    std::ifstream file(argv[1], std::ios::binary);
    char magic[9];
    if (!file.read(magic, 9) || std::memcmp(magic, "T98STRM1\n", 9) != 0) { std::fprintf(stderr, "not a controller stream recording\n"); return 2; }
    t98::Aggregator aggregator;
    aggregator.set_process_views({{"backend", "py", "rf"}, {"protocol", "py", "protocol"}, {"audio", "py", "audio"}, {"secret", "py", "secret"}});
    nlohmann::json changes = nlohmann::json::array(), checkpoints = nlohmann::json::object();
    long packets = 0, bad = 0;
    for (;;) {
        unsigned char head[13];
        if (!file.read(reinterpret_cast<char*>(head), 13)) break;
        double seconds;
        std::memcpy(&seconds, head, 8);
        const unsigned char kind = head[8];
        std::uint32_t length;
        std::memcpy(&length, head + 9, 4);
        std::string data(length, '\0');
        if (length && !file.read(&data[0], length)) break;
        if (kind == 4 && frames) {   // a display frame the Python controller sent: build it again from the replayed state
            std::vector<t98::DisplayChannel> channels;
            double center = 0, rate = 0;
            ++frame_report["frames"].get_ref<nlohmann::json::number_integer_t&>();
            if (!t98::read_snapshot_channels(data, channels, center, rate)) { frame_report["mismatches"].push_back({{"t", seconds}, {"why", "header"}}); continue; }
            double stamp = 0;
            std::memcpy(&stamp, data.data() + 40 + channels.size() * 44, 8);
            const bool idle = aggregator.spectrum.is_null();
            std::optional<t98::DisplayFrame> frame = t98::frame_from_aggregator(aggregator, channels, stamp, seconds, kWallBase + seconds, verified,
                                                                                 std::make_pair(center, rate));
            std::optional<std::string> mine = frame ? t98::encode_snapshot(channels, *frame) : std::nullopt;
            if (idle) ++frame_report["idle"].get_ref<nlohmann::json::number_integer_t&>();
            if (!mine || mine->size() != data.size()) {
                frame_report["mismatches"].push_back({{"t", seconds}, {"why", mine ? "size" : "not built"}, {"idle", idle},
                                                      {"mine", mine ? mine->size() : 0}, {"recorded", data.size()}});
                continue;
            }
            std::string expected = data;
            for (std::size_t offset : t98::snapshot_age_offsets(channels.size())) {   // wall-clock ages are not reproducible
                std::memset(&expected[offset], 0, 8);
                std::memset(&(*mine)[offset], 0, 8);
            }
            if (expected == *mine) { ++frame_report["matched"].get_ref<nlohmann::json::number_integer_t&>(); continue; }
            std::size_t at = 0;
            while (expected[at] == (*mine)[at]) ++at;
            if (frame_report["mismatches"].size() < 20)
                frame_report["mismatches"].push_back({{"t", seconds}, {"why", "bytes"}, {"idle", idle}, {"offset", at}});
            else frame_report["more"] = true;
            continue;
        }
        if (kind == 2) {   // a start or a stop builds a new supervisor, so a new aggregator
            const nlohmann::json request = nlohmann::json::parse(data, nullptr, false);
            if (request.is_object() && request.contains("action") && request["action"].is_string() &&
                (request["action"] == "start" || request["action"] == "stop")) {
                aggregator = t98::Aggregator();
                aggregator.set_process_views({{"backend", "py", "rf"}, {"protocol", "py", "protocol"}, {"audio", "py", "audio"}, {"secret", "py", "secret"}});
            }
            continue;
        }
        if (kind != 1) continue;
        t98::StatusPacket packet;
        if (!t98::decode_status_packet(data, packet)) { ++bad; changes.push_back(nullptr); ++packets; continue; }
        bool changed = aggregator.apply_packet(packet, seconds, kWallBase + seconds);
        changed = aggregator.note_report(packet.source) || changed;
        changes.push_back(changed);
        ++packets;
        if (every > 0 && packets % every == 0) checkpoints[std::to_string(packets)] = aggregator.dump();
    }
    nlohmann::json out = {{"packets", packets}, {"bad", bad}, {"changed", changes}, {"checkpoints", checkpoints}, {"final", aggregator.dump()}};
    if (frames) out["frame_report"] = frame_report;
    if (!final_frame_spec.empty()) {   // one frame from the final state, with the channel list and times of a spec file
        std::ifstream spec_file(final_frame_spec);
        const nlohmann::json spec = nlohmann::json::parse(spec_file, nullptr, false);
        std::vector<t98::DisplayChannel> channels;
        for (const auto& c : spec["channels"]) channels.push_back({c["slot"], c["number"], c["group"], c["frequency"]});
        std::optional<std::pair<double, double>> flat;
        if (spec.contains("no_spectrum")) flat = std::make_pair(spec["no_spectrum"][0].get<double>(), spec["no_spectrum"][1].get<double>());
        const auto frame = t98::frame_from_aggregator(aggregator, channels, spec["seconds"], spec["now"], spec["wall"], spec["verified"], flat);
        const auto bytes = frame ? t98::encode_snapshot(channels, *frame) : std::nullopt;
        out["final_frame"] = bytes ? nlohmann::json(base64_encode(*bytes)) : nlohmann::json(nullptr);
    }
    std::cout << out.dump() << "\n";
    return 0;
}
