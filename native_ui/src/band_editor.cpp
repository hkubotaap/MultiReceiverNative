/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// 帯域の管理 edit state (see band_editor.hpp). Texts, limits and messages are those of the former
// app/app/band_editor.py and core.rf.channel_plan.CustomBandSpec.
#include "band_editor.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <system_error>
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

namespace t98::bands {
const char* const NAME_HINT = "例: 業務用 469MHz";
const char* const GROUP_HINT = "空欄なら CH01, CH02 …";
const char* const FIRST_TIP = "いちばん低い ch の周波数です。";
const char* const COUNT_TIP = "6.25 kHz 間隔で並べる ch の数です（97 ch まで）。";
const char* const LAST_TIP = "最後の ch の周波数です。変えると ch 数を合わせます。";
const char* const GROUP_TIP = "ch 名の頭に付ける名前です（例: 業務 → 業務 CH01）。";
const char* const NUMBER_TIP = "最初の ch の番号です（2 番目以降は 1 ずつ増えます）。";
const char* const COPY_TIP = "選んだ帯域（組み込みも可）を元に、新しい帯域を作ります。";
const char* const READONLY_NOTE = "組み込みの帯域は変更できません。「複製」で元にして新しい帯域を作れます。";
const char* const NOTE =
    "受信方式は STD-T98（6.25 kHz 間隔）です。ch 数は 1 つの SDR 受信幅に入る 97 ch （606.25 kHz）まで。"
    "ch の並びは開始周波数から 6.25 kHz ずつです。"
    "保存すると受信帯域の一覧に加わります。組み込みの帯域と同じく、受信中は受信を止めずに切り替えます（プロファイルの構成によっては開き直します）。"
    "別のサンプルレートが必要な帯域はプロファイルで設定してください。";
const char* const IN_USE = "受信中の帯域は削除できません。別の帯域に切り替えてから削除してください。";

namespace {
constexpr const char* INVALID = "Invalid band field";
constexpr const char* NO_NAME = "（名前なし）";
constexpr const char* KEY_PREFIX = "u";

std::string format(const char* pattern, double value) {
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), pattern, value);
    return buffer;
}
std::string mhz(std::int64_t hz) { return format("%.5f", static_cast<double>(hz) / 1e6); }

// (code point, byte offset) of each character; invalid bytes count as one character each.
std::vector<std::pair<char32_t, std::size_t>> decode(const std::string& s) {
    std::vector<std::pair<char32_t, std::size_t>> out;
    for (std::size_t i = 0; i < s.size();) {
        const auto c = static_cast<unsigned char>(s[i]);
        const int length = c < 0x80 ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : (c >> 3) == 30 ? 4 : 1;
        char32_t value = length == 1 ? c : c & (0x7f >> length);
        int used = 1;
        for (; used < length && i + used < s.size() && (static_cast<unsigned char>(s[i + used]) & 0xc0) == 0x80; ++used)
            value = (value << 6) | (static_cast<unsigned char>(s[i + used]) & 0x3f);
        if (used != length) value = c, used = 1;
        out.emplace_back(value, i);
        i += used;
    }
    return out;
}
// The OS reason in UTF-8 (error_code::message() is in the ANSI code page on Japanese Windows).
std::string system_message(const std::error_code& error) {
    wchar_t* text = nullptr;
    const DWORD length = FormatMessageW(FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM |
                                        FORMAT_MESSAGE_IGNORE_INSERTS, nullptr, static_cast<DWORD>(error.value()),
                                        0, reinterpret_cast<wchar_t*>(&text), 0, nullptr);
    std::wstring wide = length ? std::wstring(text, length) : std::wstring();
    if (text) LocalFree(text);
    while (!wide.empty() && (wide.back() == L'\r' || wide.back() == L'\n' || wide.back() == L' ')) wide.pop_back();
    const std::string utf8 = std::filesystem::path(wide).u8string();
    return "[WinError " + std::to_string(error.value()) + "] " + (utf8.empty() ? "?" : utf8);
}
bool is_space(char32_t c) {   // Python str.isspace()
    return (c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x20) || c == 0x85 || c == 0xa0 || c == 0x1680 ||
           (c >= 0x2000 && c <= 0x200a) || c == 0x2028 || c == 0x2029 || c == 0x202f || c == 0x205f || c == 0x3000;
}
}  // namespace

std::string strip(const std::string& utf8) {
    const auto chars = decode(utf8);
    std::size_t first = 0, last = chars.size();
    while (first < last && is_space(chars[first].first)) ++first;
    while (last > first && is_space(chars[last - 1].first)) --last;
    if (first == last) return {};
    const std::size_t begin = chars[first].second, end = last < chars.size() ? chars[last].second : utf8.size();
    return utf8.substr(begin, end - begin);
}

std::size_t code_points(const std::string& utf8) { return decode(utf8).size(); }

std::string channel_label(const std::string& group, int number) {
    char digits[16];
    std::snprintf(digits, sizeof(digits), "CH%02d", number);
    return group.empty() || group == "CH" ? std::string(digits) : group + " " + digits;
}

std::string Custom::problem() const {
    if (strip(name).empty()) return "名前を入れてください。";
    if (key.rfind(KEY_PREFIX, 0) != 0) return "ユーザー定義の帯域ではありません。";
    if (count < 1 || count > MAX_CHANNELS) return "ch 数は 1〜97 にしてください（帯域幅 606.25 kHz まで）。";
    if (first_hz < 24'000'000 || first_hz > 1'766'000'000) return "周波数は 24〜1766 MHz の範囲にしてください。";
    if (code_points(group) > 12) return "ch 名の頭は 12 文字までにしてください。";
    if (first_number < 0 || first_number > 9999) return "最初の ch 番号は 0〜9999 にしてください。";
    return {};
}

Shown shown(const Builtin& band) {
    Shown s;
    s.key = band.key; s.name = band.name; s.group = band.group;
    s.first_label = band.first_label; s.last_label = band.last_label;
    s.first_hz = band.first_hz; s.last_hz = band.last_hz; s.center_hz = band.center_hz;
    s.count = band.count; s.first_number = band.first_number; s.builtin = true;
    return s;
}

Shown shown(const Custom& band) {
    Shown s;
    s.key = band.key; s.name = band.name; s.memo = band.memo;
    s.group = band.group.empty() ? "CH" : band.group;
    s.first_hz = band.first_hz;
    s.last_hz = band.first_hz + (band.count - 1) * SPACING_HZ;
    s.center_hz = band.first_hz + (band.count / 2) * SPACING_HZ;
    s.count = band.count; s.first_number = band.first_number;
    s.first_label = channel_label(s.group, band.first_number);
    s.last_label = channel_label(s.group, band.first_number + band.count - 1);
    return s;
}

std::string entry_text(const Shown& band, bool edited) {
    const std::string mark = band.builtin ? "　（組み込み）" : edited ? "　＊" : "";
    return (band.name.empty() ? NO_NAME : band.name) + mark + "\n    " + mhz(band.first_hz) + "–" +
           mhz(band.last_hz) + " MHz・" + std::to_string(band.count) + "ch";
}

std::string width_text(const Shown& band) {
    return format("%.2f", band.count * SPACING_HZ / 1000.0) + " kHz（" + std::to_string(band.count) +
           " ch × 6.25 kHz）　中心 " + mhz(band.center_hz) + " MHz";
}

std::string preview_text(const Shown& band) {
    return "ch 名: " + band.first_label + "（" + mhz(band.first_hz) + " MHz）～ " + band.last_label + "（" +
           mhz(band.last_hz) + " MHz）";
}

int count_from_last(double first_mhz, double last_mhz) {
    const double count = std::nearbyint((last_mhz - first_mhz) * 1e6 / SPACING_HZ) + 1;   // round half to even
    return static_cast<int>(std::clamp(count, 1.0, static_cast<double>(MAX_CHANNELS)));
}

std::string new_key(const std::vector<Custom>& specs) {
    for (int number = 1;; ++number) {
        const std::string key = KEY_PREFIX + std::to_string(number);
        if (std::none_of(specs.begin(), specs.end(), [&](const Custom& s) { return s.key == key; })) return key;
    }
}

std::string file_text(const std::vector<Custom>& specs) {
    nlohmann::ordered_json bands = nlohmann::ordered_json::array();
    for (const auto& s : specs)
        bands.push_back({{"key", s.key}, {"name", s.name}, {"first_hz", s.first_hz}, {"count", s.count},
                         {"group", s.group}, {"first_number", s.first_number}, {"memo", s.memo}});
    const std::string text = nlohmann::ordered_json{{"bands", bands}}.dump(1);
    std::string crlf;
    crlf.reserve(text.size() + text.size() / 8);
    for (const char c : text) {
        if (c == '\n') crlf += '\r';
        crlf += c;
    }
    return crlf;
}

void save(const std::vector<Custom>& specs, const std::filesystem::path& path) {
    if (path.empty()) throw std::runtime_error("ユーザー定義の帯域は保存できません（STD_T98_CUSTOM_BANDS が空）");
    const std::string text = file_text(specs);
    std::error_code error;
    if (!path.parent_path().empty()) std::filesystem::create_directories(path.parent_path(), error);
    if (error) throw std::runtime_error(system_message(error));
    auto temporary = path;
    temporary.replace_extension(".tmp");
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) throw std::runtime_error("書き込めません: " + temporary.u8string());
        out.write(text.data(), static_cast<std::streamsize>(text.size()));
        if (!out.flush()) throw std::runtime_error("書き込めません: " + temporary.u8string());
    }
    std::filesystem::rename(temporary, path, error);   // replaces an existing file (MoveFileEx)
    if (error) throw std::runtime_error(system_message(error) + ": " + path.u8string());
}

std::vector<Builtin> builtins_from(const nlohmann::json& catalog) {
    std::vector<Builtin> out;
    for (const auto& b : catalog.at("builtin")) {
        Builtin band;
        band.key = b.at("key"); band.name = b.at("name"); band.group = b.at("group");
        band.first_label = b.at("first_label"); band.last_label = b.at("last_label");
        band.first_hz = b.at("first_hz"); band.last_hz = b.at("last_hz"); band.center_hz = b.at("center_hz");
        band.count = b.at("count"); band.first_number = b.at("first_number");
        out.push_back(std::move(band));
    }
    return out;
}

std::vector<Custom> customs_from(const nlohmann::json& catalog) {
    std::vector<Custom> out;
    for (const auto& b : catalog.at("custom")) {
        Custom band;
        band.key = b.at("key"); band.name = b.at("name"); band.first_hz = b.at("first_hz");
        band.count = b.at("count"); band.group = b.value("group", "");
        band.first_number = b.value("first_number", 1); band.memo = b.value("memo", "");
        out.push_back(std::move(band));
    }
    return out;
}

Editor::Editor(std::vector<Builtin> builtins, std::vector<Custom> specs, std::filesystem::path path)
    : builtins_(std::move(builtins)), specs_(std::move(specs)), saved_(specs_), path_(std::move(path)) {
    if (builtins_.empty()) throw std::invalid_argument("No built-in bands");
    selected_ = specs_.empty() ? builtins_.front().key : specs_.back().key;
}

std::vector<std::pair<Shown, bool>> Editor::entries() const {
    std::vector<std::pair<Shown, bool>> out;
    for (const auto& b : builtins_) out.emplace_back(shown(b), false);
    for (const auto& s : specs_) out.emplace_back(shown(s), edited_.count(s.key) != 0);
    return out;
}

Shown Editor::current() const {
    for (const auto& s : specs_)
        if (s.key == selected_) return shown(s);
    for (const auto& b : builtins_)
        if (b.key == selected_) return shown(b);
    return shown(builtins_.front());
}

bool Editor::editable() const { return !current().builtin; }

Custom* Editor::selected_custom() {   // user keys start with "u", built-in keys never do
    for (auto& s : specs_)
        if (s.key == selected_) return &s;
    return nullptr;
}

bool Editor::refuse(const std::string& message) {
    message_ = message;
    error_ = true;
    return false;
}

void Editor::changed(const std::string& key) {
    edited_.insert(key);
    dirty_ = true;
}

void Editor::keep_selection() {
    const auto all = entries();
    if (std::none_of(all.begin(), all.end(), [&](const auto& e) { return e.first.key == selected_; }))
        selected_ = all.front().first.key;
}

bool Editor::select(const std::string& key) {
    message_.clear(); error_ = false;
    const auto all = entries();
    if (std::none_of(all.begin(), all.end(), [&](const auto& e) { return e.first.key == key; }))
        return refuse("その帯域は見つかりません。");
    selected_ = key;
    return true;
}

bool Editor::update(Field field, const std::string& text) {
    message_.clear(); error_ = false;
    Custom* spec = selected_custom();
    if (!spec) return refuse(READONLY_NOTE);
    if ((field != Field::Name && field != Field::Group && field != Field::Memo) || code_points(text) > 128)
        return refuse(INVALID);
    (field == Field::Name ? spec->name : field == Field::Group ? spec->group : spec->memo) = strip(text);
    changed(spec->key);
    return true;
}

bool Editor::update(Field field, double number) {
    message_.clear(); error_ = false;
    Custom* spec = selected_custom();
    if (!spec) return refuse(READONLY_NOTE);
    if ((field != Field::FirstMhz && field != Field::LastMhz) || !std::isfinite(number) || number < LOW_MHZ ||
        number > HIGH_MHZ)
        return refuse(INVALID);
    if (field == Field::FirstMhz)
        spec->first_hz = static_cast<std::int64_t>(std::nearbyint(number * 1e6));
    else
        spec->count = count_from_last(static_cast<double>(spec->first_hz) / 1e6, number);
    changed(spec->key);
    return true;
}

bool Editor::update(Field field, int number) {
    message_.clear(); error_ = false;
    Custom* spec = selected_custom();
    if (!spec) return refuse(READONLY_NOTE);
    if (field == Field::Count && number >= 1 && number <= MAX_CHANNELS)
        spec->count = number;
    else if (field == Field::FirstNumber && number >= 0 && number <= 9999)
        spec->first_number = number;
    else
        return refuse(INVALID);
    changed(spec->key);
    return true;
}

void Editor::add() {
    message_.clear(); error_ = false;
    Custom spec;
    spec.key = new_key(specs_); spec.name = "新しい帯域"; spec.first_hz = 469'000'000; spec.count = 10;
    specs_.push_back(spec);
    selected_ = spec.key;
    changed(spec.key);
}

void Editor::duplicate() {
    message_.clear(); error_ = false;
    const Shown band = current();
    Custom copy;
    if (const Custom* spec = selected_custom()) {
        copy = *spec;
    } else {
        copy.first_hz = band.first_hz; copy.count = band.count;
        copy.group = band.group == "CH" ? "" : band.group; copy.first_number = band.first_number;
    }
    copy.key = new_key(specs_);
    copy.name = band.name + "（コピー）";
    specs_.push_back(copy);
    selected_ = copy.key;
    changed(copy.key);
}

bool Editor::remove(const std::string& in_use) {
    message_.clear(); error_ = false;
    const Custom* spec = selected_custom();
    if (!spec) return refuse(READONLY_NOTE);
    if (spec->key == in_use) return refuse(IN_USE);
    const std::string key = spec->key;
    specs_.erase(std::remove_if(specs_.begin(), specs_.end(), [&](const Custom& s) { return s.key == key; }),
                 specs_.end());
    edited_.erase(key);
    dirty_ = true;
    selected_ = entries().back().first.key;
    return true;
}

bool Editor::save() {
    message_.clear(); error_ = false;
    std::set<std::string> names;
    for (const auto& b : builtins_) names.insert(b.name);
    std::set<std::string> seen;
    for (const auto& s : specs_) {
        std::string problem = s.problem();
        if (!problem.empty()) problem = (s.name.empty() ? NO_NAME : s.name) + ": " + problem;
        else if (seen.count(s.name) || names.count(s.name)) problem = "同じ名前の帯域があります: " + s.name;
        if (!problem.empty()) {
            selected_ = s.key;
            return refuse(problem);
        }
        seen.insert(s.name);
    }
    try {
        bands::save(specs_, path_);
    } catch (const std::exception& e) {
        return refuse(std::string("保存できませんでした:\n") + e.what());
    }
    saved_keys_ = edited_;
    saved_ = specs_;
    edited_.clear();
    dirty_ = false;
    keep_selection();
    message_ = "保存しました。";
    return true;
}

void Editor::discard() {
    message_.clear(); error_ = false;
    specs_ = saved_;
    edited_.clear();
    dirty_ = false;
    keep_selection();
}
}  // namespace t98::bands
