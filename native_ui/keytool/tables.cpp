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
#include "tables.hpp"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iterator>

extern "C" {
#include "key_store.h"
}
#include "u8fs.hpp"

namespace t98 {
namespace keytool {

namespace fs = std::filesystem;
using json = nlohmann::ordered_json;

namespace {

std::string path_in(const std::string& data_dir, const char* name) { return (fs::path(P(data_dir)) / name).u8string(); }

bool read_text(const std::string& path, std::string& text) {
    std::ifstream in(P(path), std::ios::binary);
    if (!in) return false;
    text.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    if (text.compare(0, 3, "\xEF\xBB\xBF") == 0) text.erase(0, 3);   // utf-8-sig
    return true;
}

// text_mode: Python opens these files without newline="" and Windows then writes a line feed as carriage return + line feed
bool write_text(const std::string& data_dir, const std::string& path, const std::string& text, bool text_mode = false) {
    std::error_code ec;
    fs::create_directories(P(data_dir), ec);
    std::ofstream out(P(path), std::ios::binary | std::ios::trunc);
    if (!out) return false;
    if (!text_mode) { out << text; return true; }
    for (const char c : text) { if (c == 10) out.put(13); out.put(c); }
    return true;
}

bool is_space(unsigned char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v'; }
std::string strip(const std::string& s) {
    std::size_t a = 0, b = s.size();
    while (a < b && is_space(static_cast<unsigned char>(s[a]))) ++a;
    while (b > a && is_space(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}
bool starts_with(const std::string& s, const char* prefix) { return s.compare(0, std::char_traits<char>::length(prefix), prefix) == 0; }

// int(text) for ASCII input: optional sign, digits
bool to_int(const std::string& text, long long& out) {
    if (text.empty()) return false;
    std::size_t i = 0;
    bool negative = false;
    if (text[0] == '+' || text[0] == '-') { negative = text[0] == '-'; i = 1; }
    if (i >= text.size() || text.size() - i > 18) return false;
    long long value = 0;
    for (; i < text.size(); ++i) { if (text[i] < '0' || text[i] > '9') return false; value = value * 10 + (text[i] - '0'); }
    out = negative ? -value : value;
    return true;
}

bool parse_key(const std::string& text, std::int32_t& key) { return t98_key_parse(text.data(), text.size(), 0, &key) == 0; }
std::string format_key(long long key) { char out[16]; return t98_key_format(key, out) ? std::string(out) : std::string(); }

std::string lines_with_cr_split(const std::string& text, std::vector<std::string>& lines) {   // str.splitlines()
    lines.clear();
    std::string current;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char c = text[i];
        if (c == '\n' || c == '\r') { if (c == '\r' && i + 1 < text.size() && text[i + 1] == '\n') ++i; lines.push_back(current); current.clear(); }
        else current.push_back(c);
    }
    if (!current.empty()) lines.push_back(current);
    return {};
}

}  // namespace

std::vector<std::vector<std::string>> csv_rows(const std::string& text) {
    std::vector<std::vector<std::string>> rows;
    std::vector<std::string> row;
    std::string field;
    bool quoted = false, started = false;
    auto end_row = [&] { if (started || !row.empty()) { row.push_back(field); rows.push_back(row); } else rows.push_back({}); row.clear(); field.clear(); started = false; };
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char c = text[i];
        if (quoted) {
            if (c == '"') { if (i + 1 < text.size() && text[i + 1] == '"') { field.push_back('"'); ++i; } else quoted = false; }
            else field.push_back(c);
        } else if (c == '"' && field.empty()) { quoted = true; started = true; }
        else if (c == ',') { row.push_back(field); field.clear(); started = true; }
        else if (c == '\r' || c == '\n') { if (c == '\r' && i + 1 < text.size() && text[i + 1] == '\n') ++i; end_row(); }
        else { field.push_back(c); started = true; }
    }
    if (started || !row.empty() || !field.empty()) end_row();
    return rows;
}

std::string csv_line(const std::vector<std::string>& fields) {
    std::string out;
    for (std::size_t i = 0; i < fields.size(); ++i) {
        if (i) out.push_back(',');
        const std::string& f = fields[i];
        const bool quote = f.find_first_of(",\"\r\n") != std::string::npos || (fields.size() == 1 && f.empty());
        if (!quote) { out += f; continue; }
        out.push_back('"');
        for (const char c : f) { if (c == '"') out.push_back('"'); out.push_back(c); }
        out.push_back('"');
    }
    return out + "\r\n";
}

json load_config(const std::string& data_dir) {
    std::string text;
    if (!read_text(path_in(data_dir, "key_tool_config.json"), text)) return json::object();
    const json parsed = json::parse(text, nullptr, false);
    return parsed.is_discarded() ? json::object() : parsed;
}

void save_config(const std::string& data_dir, const json& config) {
    try { write_text(data_dir, path_in(data_dir, "key_tool_config.json"), config.dump(2, ' ', false, json::error_handler_t::ignore), true); } catch (const std::exception&) {}
}

CsmAlias load_csm_alias(const std::string& data_dir) {
    CsmAlias out;
    std::string text;
    if (!read_text(path_in(data_dir, "csm_alias.csv"), text)) return out;
    for (const auto& row : csv_rows(text)) {
        if (row.empty()) continue;
        const std::string first = strip(row[0]);
        if (starts_with(first, "#") || starts_with(first, "csm")) continue;
        if (row.size() >= 2 && !first.empty()) out[first] = strip(row[1]);
    }
    return out;
}

void save_csm_alias(const std::string& data_dir, const CsmAlias& mapping) {
    std::string text = "# CSM(呼出名称記憶装置の識別信号) -> 局名エイリアス (csm,alias)\n# key_tool の [ファイル > CSM別名の編集] または手動で編集できます。\n" + csv_line({"csm", "alias"});
    for (const auto& [csm, alias] : mapping) {
        const std::string a = strip(alias), c = strip(csm);
        if (!c.empty() && !a.empty()) text += csv_line({c, a});
    }
    write_text(data_dir, path_in(data_dir, "csm_alias.csv"), text);
}

static NumberAlias load_numbers(const std::string& path, const char* header, bool need_name) {
    NumberAlias out;
    std::string text;
    if (!read_text(path, text)) return out;
    for (const auto& row : csv_rows(text)) {
        if (row.empty()) continue;
        const std::string first = strip(row[0]);
        if (starts_with(first, "#") || starts_with(first, header)) continue;
        if (row.size() < 2 || first.empty() || (need_name && strip(row[1]).empty())) continue;
        long long number = 0;
        if (to_int(first, number)) out[number] = strip(row[1]);
    }
    return out;
}

static void save_numbers(const std::string& data_dir, const std::string& path, const std::string& comments, const std::vector<std::string>& header, const NumberAlias& mapping) {
    std::string text = comments + csv_line(header);
    for (const auto& [number, name] : mapping) { const std::string n = strip(name); if (!n.empty()) text += csv_line({std::to_string(number), n}); }
    write_text(data_dir, path, text);
}

NumberAlias load_user_alias(const std::string& data_dir) { return load_numbers(path_in(data_dir, "user_alias.csv"), "user", true); }
void save_user_alias(const std::string& data_dir, const NumberAlias& mapping) {
    save_numbers(data_dir, path_in(data_dir, "user_alias.csv"), "# ユーザコード(UC, SACCH userCode 0-511) -> 別名 (user,alias)\n# key_tool の [ファイル > ユーザコード(UC)別名の編集] または手動で編集できます。\n", {"user", "alias"}, mapping);
}
NumberAlias load_maker_codes(const std::string& data_dir) { return load_numbers(path_in(data_dir, "maker_codes.csv"), "code", false); }
void save_maker_codes(const std::string& data_dir, const NumberAlias& mapping) {
    save_numbers(data_dir, path_in(data_dir, "maker_codes.csv"), "# メーカー番号 -> 名称 (code,name)\n# key_tool の [ファイル > メーカ名の編集] または手動で編集できます。\n", {"code", "name"}, mapping);
}

std::vector<Binding> load_key_bindings(const std::string& data_dir) {
    std::vector<Binding> out;
    std::string text;
    if (!read_text(path_in(data_dir, "manual_keys.csv"), text)) return out;
    for (const auto& row : csv_rows(text)) {
        if (row.empty()) continue;
        const std::string first = strip(row[0]);
        if (starts_with(first, "#") || starts_with(first, "csm")) continue;
        std::vector<std::string> cells;
        for (const auto& c : row) cells.push_back(strip(c));
        const std::string csm = cells.size() > 0 ? cells[0] : "", freq = cells.size() > 1 ? cells[1] : "", key = cells.size() > 2 ? cells[2] : "", user = cells.size() > 3 ? cells[3] : "";
        std::int32_t k = 0;
        if (!parse_key(key, k) || k <= 0) continue;
        Binding binding;
        binding.key = k;
        long long number = 0;
        if (!csm.empty()) { binding.kind = "csm"; binding.csm = csm; out.push_back(binding); }
        else if (!user.empty()) { if (to_int(user, number)) { binding.kind = "user"; binding.number = number; out.push_back(binding); } }
        else if (!freq.empty()) { if (to_int(freq, number)) { binding.kind = "freq"; binding.number = number; out.push_back(binding); } }
    }
    return out;
}

ManualKeys load_manual_keys_full(const std::string& data_dir) {
    ManualKeys keys;
    for (const auto& b : load_key_bindings(data_dir)) {
        if (b.kind == "csm") keys.by_csm[b.csm] = b.key;
        else if (b.kind == "user") keys.by_user[b.number] = b.key;
        else keys.by_freq[b.number] = b.key;
    }
    return keys;
}

void set_key_binding(const std::string& data_dir, const std::string& kind, const std::string& value, long long key) {
    const std::string path = path_in(data_dir, "manual_keys.csv");
    std::string text;
    std::vector<std::string> lines, keep;
    if (read_text(path, text)) lines_with_cr_split(text, lines); else lines = {"csm,freq_hz,key,user"};
    for (const auto& s : lines) {
        const std::string t = strip(s);
        std::string low = t;
        for (auto& c : low) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
        if (t.empty() || t[0] == '#' || starts_with(low, "csm,")) { keep.push_back(s); continue; }
        std::vector<std::string> cells;
        std::size_t from = 0;
        while (true) { const auto comma = t.find(',', from); cells.push_back(strip(t.substr(from, comma == std::string::npos ? std::string::npos : comma - from))); if (comma == std::string::npos) break; from = comma + 1; }
        const std::string rcsm = cells.size() > 0 ? cells[0] : "", rfreq = cells.size() > 1 ? cells[1] : "", ruser = cells.size() > 3 ? cells[3] : "";
        if (kind == "csm" && !rcsm.empty() && rcsm == value) continue;
        if (kind == "user" && rcsm.empty() && ruser == value) continue;
        if (kind == "freq" && rcsm.empty() && ruser.empty() && rfreq == value) continue;
        keep.push_back(s);
    }
    if (key > 0) {
        const std::string formatted = format_key(key);
        if (kind == "csm") keep.push_back(value + ",," + formatted);
        else if (kind == "user") keep.push_back(",," + formatted + "," + value);
        else keep.push_back("," + value + "," + formatted);
    }
    std::string out;
    for (std::size_t i = 0; i < keep.size(); ++i) { if (i) out += "\n"; out += keep[i]; }
    write_text(data_dir, path, out + "\n", true);
}

}  // namespace keytool
}  // namespace t98
