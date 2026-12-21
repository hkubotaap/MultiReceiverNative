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
#pragma once
#include <array>
#include <functional>
#include <string>
#include <vector>
#include "json.hpp"

namespace t98::keytool::anatomy {
using Json = nlohmann::ordered_json;
struct Region { const char* name; const char* key; int first, length; const char* description; };
inline constexpr std::array<Region, 5> regions = {{
    {"SW", "sw", 0, 20, "同期語 / Synchronization Word"},
    {"RICH", "rich_bits", 20, 16, "無線制御 / Radio Information Channel"},
    {"SACCH", "sacch_bits", 36, 60, "付随制御 / Slow Associated Control Channel"},
    {"TCH1", "tch1_bits", 96, 144, "通話・データ / Traffic Channel 1"},
    {"TCH2", "tch2_bits", 240, 144, "通話・データ / Traffic Channel 2"},
}};
struct Frame {
    Json row;
    std::string csm, csm_source, kind;
    int csm_frame = -1, raw_index = -1;
    bool problem = false;
};
struct Document {
    std::string edu, raw, error, codec = "ambe2";
    Json header = Json::object(), recording = Json::object();
    std::vector<Frame> frames;
    std::vector<std::string> raw_frames, warnings;
    bool aligned = false, cancelled = false;
    std::size_t malformed = 0;
};
struct FrameRole { int f, m; bool valid, from_bits; };
FrameRole frame_role(const Document& doc, std::size_t frame);
Document load(const std::string& edu, const std::string& raw, const std::function<bool()>& cancelled = {});
Json normalize(Json row);
bool valid_csm(const std::string& csm);
std::string bits_from_hex(const std::string& text);
std::string hex_from_bits(const std::string& bits);
std::string section_bits(const Document& doc, std::size_t frame, int region, std::string* source = nullptr);
// Analysis is lazy: only the selected frame is decoded. Received bits never come from reconstructed values.
Json inspect(const Document& doc, std::size_t frame);
// Full-recording overview; CRC-passing non-voice payloads are grouped per TCH.
// Returns null on cancellation, so a partial tally can never look complete.
Json summarize(const Document& doc, const std::function<bool()>& cancelled = {});
}  // namespace t98::keytool::anatomy
