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
// 帯域の管理: the user bands' edit state (list, form, 新規 / 複製 / 削除 / 保存), formerly app/app/band_editor.py.
// No ImGui here, so tests/band_editor_test.cpp runs it directly. The built-in bands come from the controller
// (core.rf.channel_plan stays the definition every receiver process uses); the user bands are written to the
// same custom_bands.json, byte for byte as channel_plan.save_custom_specs does, and the controller reloads it.
#include "json.hpp"
#include <cstdint>
#include <filesystem>
#include <set>
#include <string>
#include <vector>

namespace t98::bands {
constexpr std::int64_t SPACING_HZ = 6250;
constexpr int MAX_CHANNELS = 97;
constexpr double LOW_MHZ = 24.0, HIGH_MHZ = 1766.0;

extern const char* const NAME_HINT;
extern const char* const GROUP_HINT;
extern const char* const FIRST_TIP;
extern const char* const COUNT_TIP;
extern const char* const LAST_TIP;
extern const char* const GROUP_TIP;
extern const char* const NUMBER_TIP;
extern const char* const COPY_TIP;
extern const char* const READONLY_NOTE;
extern const char* const NOTE;
extern const char* const IN_USE;

// One built-in band as the controller describes it (only what the window shows or copies).
struct Builtin {
    std::string key, name, group, first_label, last_label;
    std::int64_t first_hz = 0, last_hz = 0, center_hz = 0;
    int count = 0, first_number = 1;
};

// channel_plan.CustomBandSpec.
struct Custom {
    std::string key, name;
    std::int64_t first_hz = 0;
    int count = 0;
    std::string group;
    int first_number = 1;
    std::string memo;
    // Empty when the band can be received, else the Japanese reason (CustomBandSpec.validate).
    std::string problem() const;
};

// What the list and the form show of one band, built-in or user.
struct Shown {
    std::string key, name, group, first_label, last_label, memo;
    std::int64_t first_hz = 0, last_hz = 0, center_hz = 0;
    int count = 0, first_number = 1;
    bool builtin = false;
};
Shown shown(const Builtin& band);
Shown shown(const Custom& band);
std::string channel_label(const std::string& group, int number);   // ChannelInfo.label

std::string entry_text(const Shown& band, bool edited);
std::string width_text(const Shown& band);
std::string preview_text(const Shown& band);
int count_from_last(double first_mhz, double last_mhz);
std::string new_key(const std::vector<Custom>& specs);
std::string strip(const std::string& utf8);           // Python str.strip()
std::size_t code_points(const std::string& utf8);    // Python len()

// custom_bands.json in channel_plan.save_custom_specs's form: json.dumps(indent=1, ensure_ascii=False)
// written in text mode (CRLF). Throws std::runtime_error with the reason.
std::string file_text(const std::vector<Custom>& specs);
void save(const std::vector<Custom>& specs, const std::filesystem::path& path);
// The controller's band_manager catalog (Controller._band_catalog).
std::vector<Builtin> builtins_from(const nlohmann::json& catalog);
std::vector<Custom> customs_from(const nlohmann::json& catalog);

class Editor {
public:
    enum class Field { Name, FirstMhz, Count, LastMhz, Group, FirstNumber, Memo };
    // ``path`` empty: user bands cannot be saved (STD_T98_CUSTOM_BANDS="").
    Editor(std::vector<Builtin> builtins, std::vector<Custom> specs, std::filesystem::path path);

    std::vector<std::pair<Shown, bool>> entries() const;   // (band, edited)
    Shown current() const;
    bool editable() const;
    // The operations set message/error; they return false (and change nothing) when refused.
    bool select(const std::string& key);
    bool update(Field field, const std::string& text);
    bool update(Field field, double number);
    bool update(Field field, int number);
    void add();
    void duplicate();
    bool remove(const std::string& in_use);
    bool save();   // true: saved; saved_keys() are the bands it changed
    void discard();

    const std::string& selected() const { return selected_; }
    bool dirty() const { return dirty_; }
    const std::string& message() const { return message_; }
    bool error() const { return error_; }
    const std::set<std::string>& saved_keys() const { return saved_keys_; }
    const std::vector<Custom>& specs() const { return specs_; }

private:
    Custom* selected_custom();
    bool refuse(const std::string& message);
    void changed(const std::string& key);
    void keep_selection();
    std::vector<Builtin> builtins_;
    std::vector<Custom> specs_, saved_;
    std::filesystem::path path_;
    std::set<std::string> edited_, saved_keys_;
    std::string selected_, message_;
    bool dirty_ = false, error_ = false;
};
}  // namespace t98::bands
