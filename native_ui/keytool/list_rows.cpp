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
#include "list_rows.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

namespace {

std::string format(const char* pattern, double v) { char out[64]; std::snprintf(out, sizeof out, pattern, v); return out; }
bool digits(const std::string& s, std::size_t from, std::size_t count) { if (from + count > s.size()) return false; for (std::size_t i = from; i < from + count; ++i) if (s[i] < '0' || s[i] > '9') return false; return true; }

// _build_dcr_channel_map: the registered 351 MHz stations with their numbers (air = aerial)
const std::map<long long, std::pair<int, bool>>& dcr_channels() {
    static const std::map<long long, std::pair<int, bool>> table = [] {
        std::map<long long, std::pair<int, bool>> m;
        auto put = [&](long long base, int start, int count, bool air) { for (int i = 0; i < count; ++i) m[base + i * 6250LL] = {start + i, air}; };
        put(351200000, 1, 30, false); put(351387500, 31, 40, false); put(351031250, 71, 12, false); put(351168750, 1, 5, true); put(351106250, 6, 10, true);
        return m;
    }();
    return table;
}

}  // namespace

std::optional<long long> name_frequency(const std::string& path) {
    const std::string name = file_name(path);
    // _ch\d+_(\d{6,10})_
    for (std::size_t i = 0; i + 3 < name.size(); ++i) {
        if (name[i] != '_' || name[i + 1] != 'c' || name[i + 2] != 'h') continue;
        std::size_t p = i + 3, n = 0;
        while (p + n < name.size() && name[p + n] >= '0' && name[p + n] <= '9') ++n;
        for (std::size_t channel = n; channel >= 1; --channel) {   // backtracking over the channel digits
            if (p + channel >= name.size() || name[p + channel] != '_') continue;
            const std::size_t q = p + channel + 1;
            std::size_t count = 0;
            while (q + count < name.size() && name[q + count] >= '0' && name[q + count] <= '9') ++count;
            for (std::size_t use = std::min<std::size_t>(count, 10); use >= 6; --use)
                if (q + use < name.size() && name[q + use] == '_') return std::stoll(name.substr(q, use));
        }
    }
    return std::nullopt;
}

std::string channel_label(long long frequency) {
    const auto it = dcr_channels().find(frequency);
    if (it != dcr_channels().end()) return "ch" + std::to_string(it->second.first) + (it->second.second ? "a" : "");
    long long d = frequency - 467000000LL;
    if (d >= 0 && d % 6250 == 0 && d / 6250 < 65) return "ch" + std::to_string(d / 6250 + 1);
    d = frequency - 154443750LL;
    if (d >= 0 && d % 6250 == 0 && d / 6250 < 28) { const long long i = d / 6250; return i < 19 ? "ch" + std::to_string(i + 1) : "D" + std::to_string(i - 18); }
    return "chNA";
}

std::string frequency_label(long long frequency, const RecordingFields& plan) {
    if (const auto* info = plan.plan_channel(frequency)) {
        char number[16];
        std::snprintf(number, sizeof number, "CH%02d", info->number);
        return info->group != "" && info->group != "CH" ? info->group + " " + number : std::string(number);
    }
    return channel_label(frequency);
}

std::string user_label(long long uc, const NumberAlias& user_alias) {
    const auto it = user_alias.find(uc);
    if (it != user_alias.end() && !it->second.empty()) return std::to_string(uc) + "(" + it->second + ")";
    return uc == 0 ? "0(一斉)" : std::to_string(uc);
}

std::string crc_color(const std::optional<double>& pct) {
    if (!pct) return "#6b7280";
    if (*pct <= 50) return "#b42318";
    if (*pct <= 70) return "#956300";
    if (*pct <= 80) return "#1763ae";
    return "#217a45";
}

std::string level_label(const std::optional<double>& db) { return db ? format("%+.1f", *db) + "dB" : "-"; }

std::vector<std::string> recording_row(const std::string& path, std::optional<double> duration, const RecordingFields& plan) {
    const std::string b = file_name(path);
    std::string when;
    if (b.size() >= 15 && digits(b, 0, 8) && b[8] == '_' && digits(b, 9, 6)) when = b.substr(4, 2) + "/" + b.substr(6, 2) + " " + b.substr(9, 2) + ":" + b.substr(11, 2) + ":" + b.substr(13, 2);
    else {
        // os.path.splitext(b)[0][:16]: by characters, not bytes
        std::string stem = b;
        const auto dot = stem.find_last_of('.');
        if (dot != std::string::npos && dot > 0 && stem.find_first_not_of('.') < dot) stem = stem.substr(0, dot);
        std::size_t chars = 0, end = 0;
        while (end < stem.size() && chars < 16) { ++end; while (end < stem.size() && (static_cast<unsigned char>(stem[end]) & 0xC0) == 0x80) ++end; ++chars; }
        when = stem.substr(0, end);
    }
    const auto freq = name_frequency(path);
    return {when, freq && *freq ? frequency_label(*freq, plan) : "", freq && *freq ? format("%.5f", static_cast<double>(*freq) / 1e6) : "", duration ? format("%.1f", *duration) + "s" : "?", "", "", "", "", "", "", ""};
}

json SortKey::to_json() const {
    switch (kind) {
        case Kind::Number: return number == std::floor(number) && std::fabs(number) < 9e15 ? json(static_cast<long long>(number)) : json(number);
        case Kind::Text: return text;
        case Kind::Channel: return plan ? json::array({0, text, channel_number}) : json::array({1, "", plain});
        default: return nullptr;
    }
}

bool operator<(const SortKey& a, const SortKey& b) {
    if (a.kind == SortKey::Kind::Channel) {
        if (a.plan != b.plan) return a.plan;   // (0, ...) before (1, ...)
        if (a.plan) return a.text != b.text ? a.text < b.text : a.channel_number < b.channel_number;
        return a.plain < b.plain;
    }
    if (a.kind == SortKey::Kind::Text) return a.text < b.text;
    return a.number < b.number;
}

std::optional<double> RowModel::crc_pct(const std::string& path) { const auto& s = fields_.summary(path); return s ? s->crc_pct : std::nullopt; }

RowDetails RowModel::details(const std::string& path) {
    RowDetails d;
    const auto pct = crc_pct(path);
    const auto duration = fields_.duration(path);
    const auto& summary = fields_.summary(path);
    const auto expected = duration ? std::optional<long long>(static_cast<long long>(std::nearbyint(*duration / .08))) : std::nullopt;
    const auto [loss, gap] = gap_values(summary, expected);
    const HeaderInfo header = fields_.header(path);
    const std::string csm = header.ok && header.csm ? *header.csm : "";
    const Value secret = fields_.field(path, "secret");
    std::string alias_text;
    if (!csm.empty()) { const auto it = alias_.find(csm); if (it != alias_.end()) alias_text = it->second; }
    d.color = loss && *loss != 0 ? "#956300" : !loss ? "#6b7280" : crc_color(pct);
    d.csm = !alias_text.empty() ? alias_text + " (" + csm + ")" : csm;
    if (d.csm.empty()) d.csm = "-";
    d.uc = summary && summary->uc ? user_label(*summary->uc, user_alias_) : "-";
    d.secret = secret.kind == Value::Kind::Bool ? (secret.b ? "秘話" : "平文") : "?";
    d.crc = pct ? format("%.0f", *pct) + "%" : "-";
    d.loss = loss ? format("%.1f", *loss) + "%" : "不明";
    d.gap = gap ? std::to_string(*gap) : "不明";
    d.level = level_label(levels_.level_db(path));
    if (secret.kind == Value::Kind::Bool && secret.b && summary && summary->ext) d.secret = "拡張秘話";
    if (fields_.field(path, "codec").s == "RALCWI") d.secret = std::string("RALCWI・") + (secret.kind == Value::Kind::Bool ? (secret.b ? "秘話" : "平文") : "不明");
    if (header.ok && header.freq_hz && *header.freq_hz && !name_frequency(path)) { d.ch = frequency_label(*header.freq_hz, fields_); d.freq = format("%.5f", static_cast<double>(*header.freq_hz) / 1e6); }
    return d;
}

SortKey RowModel::sort_value(const std::string& path, const std::string& column) {
    SortKey key;
    auto number = [&](double v) { key.kind = SortKey::Kind::Number; key.number = v; return key; };
    auto text = [&](const std::string& v) { key.kind = SortKey::Kind::Text; key.text = v; return key; };
    if (column == "time") return text(file_name(path));
    if (column == "ch" || column == "freq") {
        long long freq = name_frequency(path).value_or(0);
        if (!freq) { const HeaderInfo h = fields_.header(path); freq = h.ok && h.freq_hz ? *h.freq_hz : 0; }
        if (!freq) return key;
        if (column == "freq") return number(static_cast<double>(freq));
        key.kind = SortKey::Kind::Channel;
        if (const auto* info = fields_.plan_channel(freq)) { key.plan = true; key.text = info->group; key.channel_number = info->number; }
        else key.plain = freq;
        return key;
    }
    if (column == "dur") { const auto d = fields_.duration(path); return d ? number(*d) : key; }
    if (column == "csm") {
        const HeaderInfo h = fields_.header(path);
        const std::string csm = h.ok && h.csm ? *h.csm : "";
        if (csm.empty()) return key;
        const auto it = alias_.find(csm);
        return text(it != alias_.end() && !it->second.empty() ? it->second : csm);
    }
    if (column == "uc") { const auto& s = fields_.summary(path); return s && s->uc ? number(static_cast<double>(*s->uc)) : key; }
    if (column == "secret") { const Value v = fields_.field(path, "secret"); return v.kind == Value::Kind::Bool ? number(v.b ? 1 : 0) : key; }
    if (column == "crc") { const auto pct = crc_pct(path); return pct ? number(*pct) : key; }
    if (column == "level") { const auto db = levels_.level_db(path); return db ? number(*db) : key; }
    if (column == "loss" || column == "gap") {
        const auto d = fields_.duration(path);
        const auto expected = d ? std::optional<long long>(static_cast<long long>(std::nearbyint(*d / .08))) : std::nullopt;
        const auto [loss, gap] = gap_values(fields_.summary(path), expected);
        if (column == "loss") return loss ? number(*loss) : key;
        return gap ? number(static_cast<double>(*gap)) : key;
    }
    return key;
}

std::vector<std::string> RowModel::sort_files(const std::vector<std::string>& files, const std::string& column, bool descending) {
    std::vector<std::pair<std::string,std::string>> named;named.reserve(files.size());
    for(const auto& path:files)named.emplace_back(file_name(path),path);
    std::stable_sort(named.begin(),named.end(),[&](const auto& a,const auto& b){return column=="time"&&!descending?a.first<b.first:a.first>b.first;});
    std::vector<std::string> newest;newest.reserve(named.size());
    for(auto& entry:named)newest.push_back(std::move(entry.second));
    if(column=="time")return newest;
    std::vector<std::pair<SortKey, std::string>> known;
    std::vector<std::string> unknown;
    for (const auto& path : newest) { SortKey k = sort_value(path, column); if (k.kind == SortKey::Kind::None) unknown.push_back(path); else known.emplace_back(std::move(k), path); }
    if (descending) std::stable_sort(known.begin(), known.end(), [](const auto& a, const auto& b) { return b.first < a.first; });
    else std::stable_sort(known.begin(), known.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
    std::vector<std::string> out;
    for (auto& k : known) out.push_back(std::move(k.second));
    out.insert(out.end(), unknown.begin(), unknown.end());
    return out;
}

}  // namespace keytool
}  // namespace t98
