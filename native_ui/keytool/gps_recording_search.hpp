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
#include <sstream>
#include <set>
#include <map>
#include "gps_analysis.hpp"
#include "permit_list_filter.hpp"

namespace t98::keytool::anatomy {
// Compact, immutable search index for one recording. The full message list is not retained.
inline Json gps_recording_index(const Document& doc, const std::function<bool()>& cancelled = {}) {
    const auto gps = analyze_gps(doc, cancelled);
    if (gps.is_null()) return nullptr;
    Json out = {{"edu", doc.edu}, {"raw", doc.raw}, {"data_frames", gps.value("data_frames", 0)},
        {"messages", 0}, {"positions", 0}, {"frame", -1}, {"protocols", ""},
        {"csms", Json::array()}, {"recording", doc.recording}, {"error", gps.value("error", "")},
        {"truncated", gps.value("truncated", false)}, {"by_protocol", Json::object()}, {"transport", doc.codec == "dqpsk" ? "DQPSK" : "4FSK"}};
    std::set<std::string> csms, protocols;
    for (const auto& frame : doc.frames) if (!frame.csm.empty()) csms.insert(frame.csm);
    if (gps.contains("messages")) for (const auto& message : gps["messages"]) {
        if (message.value("status", "") != "ok") continue;
        out["messages"] = out["messages"].get<int>() + 1;
        if (out["frame"].get<int>() < 0) out["frame"] = message["frame"];
        protocols.insert(message.value("protocol", ""));
        auto& stats = out["by_protocol"][message.value("protocol", "")];
        if (stats.is_null()) stats = {{"messages", 0}, {"positions", 0}};
        stats["messages"] = stats["messages"].get<int>() + 1;
        if (message["fields"].value("position_valid", false)) stats["positions"] = stats["positions"].get<int>() + 1;
        if (message["fields"].value("position_valid", false)) out["positions"] = out["positions"].get<int>() + 1;
    }
    for (const auto& csm : csms) out["csms"].push_back(csm);
    std::string names; for (const auto& protocol : protocols) { if (!names.empty()) names += " / "; names += protocol; }
    out["protocols"] = names;
    return out;
}

inline bool gps_recording_matches(const Json& row, int mode, const std::string& protocol, const std::string& query,
                                  const std::map<std::string, std::string>& aliases = {}) {
    if (!row.value("error", "").empty()) return false;
    if (mode != 3 && row.value(mode == 0 ? "data_frames" : mode == 1 ? "messages" : "positions", 0) == 0) return false;
    if (!protocol.empty() && row.value("protocols", "").find(protocol) == std::string::npos) return false;
    if (!protocol.empty() && mode == 2 && row["by_protocol"][protocol].value("positions", 0) == 0) return false;
    std::string haystack = row.dump();
    for (const auto& csm : row["csms"]) { const auto found = aliases.find(csm.get<std::string>()); if (found != aliases.end()) haystack += " " + found->second; }
    haystack = permit_search_text(haystack);
    std::istringstream words(permit_search_text(query)); std::string word;
    while (words >> word) if (haystack.find(word) == std::string::npos) return false;
    return true;
}
} // namespace t98::keytool::anatomy
