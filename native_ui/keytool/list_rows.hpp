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
// The recording list's rows and order (key_tool.py: recording_row, KeyTool._row_details, _sort_value, sort_files, channel_label, frequency_label, _user_label, _crc_color):
// the texts of each column, the colour of the name, and the sort keys. tests/test_keytool_rows_native.py.
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "filters.hpp"
#include "reception_levels.hpp"

namespace t98 {
namespace keytool {

std::optional<long long> name_frequency(const std::string& path);              // _ch<N>_<frequency>_ in the name
std::string channel_label(long long frequency);                                 // post_decode.channel_label: "ch12", "ch3a", "chNA"
std::string frequency_label(long long frequency, const RecordingFields& plan);  // the plan's "3R CH05", else channel_label
std::string user_label(long long uc, const NumberAlias& user_alias);            // "N(alias)", "0(一斉)" for 0 without an alias
std::string crc_color(const std::optional<double>& pct);
std::string level_label(const std::optional<double>& db);                       // "-" or "+3.5dB"

// the eleven columns shown at once from the name alone: when, channel, frequency, length, then the ones filled in later
std::vector<std::string> recording_row(const std::string& path, std::optional<double> duration, const RecordingFields& plan);

struct RowDetails {
    std::string color, csm, uc, secret, crc, loss, gap, level;
    std::optional<std::string> ch, freq;   // only when the name carries no frequency
};

// the sort keys: a column's value as an ordered key; "none" sorts last in either direction
struct SortKey {
    enum class Kind { None, Number, Text, Channel } kind = Kind::None;
    double number = 0;
    std::string text;                       // Text, or the Channel group
    long long channel_number = 0, plain = 0; // Channel: (0, group, number) for a plan channel, (1, "", frequency) for the others
    bool plan = false;
    nlohmann::ordered_json to_json() const;
};
bool operator<(const SortKey& a, const SortKey& b);

class RowModel {
public:
    RowModel(RecordingFields& fields, ReceptionLevels& levels, CsmAlias csm_alias, NumberAlias user_alias) : fields_(fields), levels_(levels), alias_(std::move(csm_alias)), user_alias_(std::move(user_alias)) {}
    RowDetails details(const std::string& path);
    SortKey sort_value(const std::string& path, const std::string& column);   // time ch freq dur csm uc secret crc level loss gap kind
    std::vector<std::string> sort_files(const std::vector<std::string>& files, const std::string& column, bool descending);
    std::optional<double> crc_pct(const std::string& path);
private:
    RecordingFields& fields_;
    ReceptionLevels& levels_;
    CsmAlias alias_;
    NumberAlias user_alias_;
};

}  // namespace keytool
}  // namespace t98
