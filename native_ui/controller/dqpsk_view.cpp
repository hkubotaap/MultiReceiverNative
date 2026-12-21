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
#include "dqpsk_view.hpp"

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "preferences.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace dqpsk_view {
namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

const std::vector<std::string> kHeaders = {"MHz", "CSM", "CRC合格", "CRC不一致候補", "PICH合格", "CFO Hz", "集中度", "欠落samples"};
std::string note() { return "1005の座標は基準局アンテナ基準点です。MSMのTOWには週番号がありません。\nCRC合格は測位品質を保証しません。CSM・GNSS受信機情報・無線機識別は別の情報です。"; }

namespace {
constexpr std::uintmax_t kTailBytes = 8 * 1024 * 1024;
constexpr std::size_t kMaxMessages = 500;

std::string fixed(const json& state, const char* key, int digits, double fallback) {
    double v = fallback;
    const auto it = state.find(key);
    if (it != state.end()) {
        if (it->is_boolean()) v = it->get<bool>() ? 1 : 0;
        else if (it->is_number()) v = it->get<double>();
        else throw std::runtime_error("unsupported format");
    }
    char b[64];
    std::snprintf(b, sizeof b, "%.*f", digits, v);
    return b;
}

std::string text_or(const json& state, const char* key, const char* fallback) {
    const auto it = state.find(key);
    if (it == state.end()) return fallback;
    return python_str(*it);
}

bool truthy(const json& v) {
    if (v.is_null()) return false;
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    if (v.is_string()) return !v.get_ref<const std::string&>().empty();
    return !v.empty();
}

std::string py_repr_path(const std::string& s) {   // repr() of a str: single quotes, backslashes doubled
    std::string out = "'";
    for (char c : s) { if (c == '\\') out += "\\\\"; else if (c == '\'') out += "\\'"; else out += c; }
    return out + "'";
}
}  // namespace

std::vector<std::string> row_values(const json& state) {
    if (!state.is_object() || !state.contains("frequency_hz") || !state["frequency_hz"].is_number()) throw std::runtime_error("frequency_hz");
    char mhz[64];
    std::snprintf(mhz, sizeof mhz, "%.6f", state["frequency_hz"].get<double>() / 1e6);
    const auto csm = state.find("csm");
    return {mhz, csm != state.end() && truthy(*csm) ? python_str(*csm) : std::string("—"), text_or(state, "packets", "0"), text_or(state, "crc_failures", "0"), text_or(state, "pich_valid", "0"),
            fixed(state, "cfo_hz", 1, 0), fixed(state, "concentration", 4, 0), text_or(state, "dropped_samples", "0")};
}

std::string details(const json& value) { return value.dump(2, ' ', false); }

std::string message_label(const json& event) {
    const json fields = event.contains("fields") && event["fields"].is_object() ? event["fields"] : json::object();
    auto get = [&](const json& o, const char* key, const char* fallback) { const auto it = o.find(key); return it == o.end() ? std::string(fallback) : python_str(*it); };
    return "RTCM " + get(fields, "message_type", "None") + " / TOW " + get(fields, "epoch_tow_ms", "—") + " / sample " + get(event, "sample_offset", "None");
}

std::pair<json, std::vector<json>> load_session(const std::string& filename) {
    const fs::path path = P(filename);
    std::error_code ec;
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error(fs::exists(path, ec) ? "[Errno 13] Permission denied: " + py_repr_path(filename) : "[Errno 2] No such file or directory: " + py_repr_path(filename));
    const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    json state = json::parse(text, nullptr, false);
    if (state.is_discarded()) throw std::runtime_error("invalid JSON");
    if (!state.is_object() || !state.contains("frequency_hz") || !state["frequency_hz"].is_number()) throw std::runtime_error("受信セッションのメタデータではありません。");
    std::vector<json> rows;
    const fs::path events = path.parent_path() / "analysis.jsonl";
    if (fs::exists(events, ec)) {
        std::ifstream log(events, std::ios::binary);
        const std::uintmax_t size = fs::file_size(events, ec);
        const std::uintmax_t start = size > kTailBytes ? size - kTailBytes : 0;
        log.seekg(static_cast<std::streamoff>(start));
        std::string line;
        if (start) std::getline(log, line);
        while (std::getline(log, line)) {
            const json event = json::parse(line, nullptr, false);   // a live session may end in a partial line
            if (event.is_object() && event.contains("event") && event["event"] == "packet") rows.push_back(event);
        }
    }
    if (rows.size() > kMaxMessages) rows.erase(rows.begin(), rows.end() - static_cast<std::ptrdiff_t>(kMaxMessages));
    return {state, rows};
}

}  // namespace dqpsk_view
}  // namespace t98
