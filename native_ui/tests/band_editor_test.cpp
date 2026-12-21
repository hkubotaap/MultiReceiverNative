/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// bands::Editor (帯域の管理). No arguments: the unit checks below. --script: reads
// {"catalog": <controller band_manager>, "in_use": key, "ops": [{"op": ..., "field": ..., "value": ...}]}
// from stdin and prints the window's view after each op as one JSON line (app/tests/test_band_editor_native.py).
#include "band_editor.hpp"
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <fcntl.h>
#include <io.h>

namespace {
using t98::bands::Editor;
using Field = Editor::Field;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

nlohmann::json view(const Editor& e) {
    const auto band = e.current();
    nlohmann::json entries = nlohmann::json::array();
    for (const auto& [entry, edited] : e.entries())
        entries.push_back({{"key", entry.key}, {"text", t98::bands::entry_text(entry, edited)}, {"builtin", entry.builtin}});
    return {{"entries", entries}, {"selected", e.selected()}, {"editable", e.editable()}, {"dirty", e.dirty()},
            {"form", {{"name", band.name}, {"first_mhz", band.first_hz / 1e6}, {"count", band.count},
                      {"last_mhz", band.last_hz / 1e6}, {"group", band.group == "CH" ? "" : band.group},
                      {"first_number", band.first_number}, {"memo", band.memo}}},
            {"width", t98::bands::width_text(band)}, {"preview", t98::bands::preview_text(band)},
            {"message", e.message()}, {"error", e.error()}};
}

bool apply(Editor& e, const nlohmann::json& op, const std::string& in_use) {
    const std::string name = op.at("op");
    if (name == "select") return e.select(op.at("key"));
    if (name == "add") return e.add(), true;
    if (name == "duplicate") return e.duplicate(), true;
    if (name == "discard") return e.discard(), true;
    if (name == "delete") return e.remove(in_use);
    if (name == "save") return e.save();
    if (name != "update") throw std::runtime_error("unknown op");
    const std::string field = op.at("field");
    const auto& value = op.at("value");
    const Field f = field == "name" ? Field::Name : field == "group" ? Field::Group : field == "memo" ? Field::Memo
                  : field == "first_mhz" ? Field::FirstMhz : field == "last_mhz" ? Field::LastMhz
                  : field == "count" ? Field::Count : Field::FirstNumber;
    const bool known = field == "name" || field == "group" || field == "memo" || field == "first_mhz" ||
                       field == "last_mhz" || field == "count" || field == "first_number";
    if (!known || value.is_boolean()) return e.update(Field::Count, std::string());   // refused like the controller
    if (value.is_string()) return e.update(f, value.get<std::string>());
    if (value.is_number_integer() && f != Field::FirstMhz && f != Field::LastMhz) return e.update(f, value.get<int>());
    return e.update(f, value.get<double>());
}

int script() {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    const std::string input{std::istreambuf_iterator<char>(std::cin), std::istreambuf_iterator<char>()};
    const auto request = nlohmann::json::parse(input);
    const auto& catalog = request.at("catalog");
    const auto& path = catalog.at("path");
    Editor e(t98::bands::builtins_from(catalog), t98::bands::customs_from(catalog),
             path.is_string() ? std::filesystem::u8path(path.get<std::string>()) : std::filesystem::path());
    const std::string in_use = request.value("in_use", "");
    std::cout << view(e).dump() << '\n';
    for (const auto& op : request.at("ops")) {
        auto line = view(e);
        const bool ok = apply(e, op, in_use);
        line = view(e);
        line["ok"] = ok;
        nlohmann::json saved = nlohmann::json::array();
        for (const auto& k : e.saved_keys()) saved.push_back(k);
        line["saved_keys"] = saved;
        std::cout << line.dump() << '\n';
    }
    return 0;
}

t98::bands::Builtin builtin(const char* key, const char* name, std::int64_t first, int count, const char* group) {
    t98::bands::Builtin b;
    b.key = key; b.name = name; b.group = group; b.first_hz = first; b.count = count;
    b.last_hz = first + (count - 1) * t98::bands::SPACING_HZ;
    b.center_hz = first + (count / 2) * t98::bands::SPACING_HZ;
    b.first_label = t98::bands::channel_label(group, 1);
    b.last_label = t98::bands::channel_label(group, count);
    return b;
}

void unit(const std::filesystem::path& folder) {
    using namespace t98::bands;
    // Python str.strip()/len() and CH labels.
    check(strip("　 業務 469\t") == "業務 469" && strip(" 　 ").empty() && code_points("業務ab") == 4, "strip");
    check(channel_label("", 1) == "CH01" && channel_label("CH", 7) == "CH07" && channel_label("業務", 12) == "業務 CH12", "label");
    check(count_from_last(469.0, 469.0125) == 3 && count_from_last(469.0, 400.0) == 1 && count_from_last(469.0, 480.0) == 97, "count");

    const auto path = folder / L"帯域" / "custom_bands.json";
    Editor e({builtin("467", "467MHz 免許局（65ch）", 467'000'000, 65, "467"),
              builtin("154", "154MHz 免許局（28ch）", 154'443'750, 28, "154")}, {}, path);
    check(e.selected() == "467" && !e.editable() && !e.dirty(), "opened on the first built-in (no user bands)");
    check(!e.update(Field::Name, std::string("x")) && e.error() && e.message() == READONLY_NOTE, "built-ins are read-only");
    e.add();
    check(e.selected() == "u1" && e.editable() && e.dirty(), "add");
    check(e.update(Field::Name, std::string("業務 469")) && e.update(Field::Count, 16), "edit");
    check(std::abs(e.current().last_hz / 1e6 - 469.09375) < 1e-9, "last follows the count");
    check(width_text(e.current()).rfind("100.00 kHz", 0) == 0, "width");
    check(entry_text(e.entries().back().first, e.entries().back().second).rfind("業務 469　＊", 0) == 0, "edited mark");
    check(e.update(Field::LastMhz, 469.0125) && e.update(Field::Group, std::string("業務")) && e.current().count == 3, "last sets the count");
    check(preview_text(e.current()) == "ch 名: 業務 CH01（469.00000 MHz）～ 業務 CH03（469.01250 MHz）", "preview");
    check(!e.update(Field::Count, 0) && !e.update(Field::FirstMhz, 5.0) && !e.update(Field::Name, 1) &&
          e.message() == "Invalid band field" && e.current().count == 3, "bad values refused");
    check(e.save() && e.message() == "保存しました。" && !e.dirty() && !e.error(), "save");
    check(e.saved_keys() == std::set<std::string>{"u1"}, "saved keys");
    std::ifstream in(path, std::ios::binary);
    const std::string written{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
    check(written == file_text(e.specs()) && written.find("\r\n") != std::string::npos, "file written (CRLF)");
    check(!std::filesystem::exists(path.parent_path() / "custom_bands.tmp"), "temporary file replaced");
    // The band in use cannot be deleted; a duplicate name is refused with that band selected.
    check(!e.remove("u1") && e.error() && e.message().rfind("受信中の帯域は削除できません", 0) == 0, "in use");
    e.duplicate();
    check(e.selected() == "u2" && e.current().name == "業務 469（コピー）" && e.current().group == "業務", "duplicate keeps the fields");
    check(e.update(Field::Name, std::string("業務 469")) && !e.save(), "duplicate name");
    check(e.error() && e.message() == "同じ名前の帯域があります: 業務 469" && e.selected() == "u2", "duplicate name selected");
    e.discard();
    check(e.entries().size() == 3 && e.selected() == "467" && !e.dirty(), "discard");
    // A built-in copy takes the built-in's raster; its name must be unique against the built-ins.
    e.select("467");
    e.duplicate();
    check(e.current().first_hz == 467'000'000 && e.current().count == 65 && e.current().group == "467", "built-in copy");
    check(e.update(Field::Name, std::string(" 467MHz 免許局（65ch） ")) && !e.save() &&
          e.message() == "同じ名前の帯域があります: 467MHz 免許局（65ch）", "built-in names are taken");
    check(e.update(Field::Name, std::string("")) && !e.save() && e.message() == "（名前なし）: 名前を入れてください。", "empty name");
    // Saving refused: no file for user bands.
    Editor off({builtin("467", "467MHz 免許局（65ch）", 467'000'000, 65, "467")}, {}, {});
    off.add();
    check(!off.save() && off.message() == "保存できませんでした:\nユーザー定義の帯域は保存できません（STD_T98_CUSTOM_BANDS が空）", "no path");
    check(!off.select("nope") && off.message() == "その帯域は見つかりません。", "unknown band");
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "--script") return script();
        const auto folder = std::filesystem::temp_directory_path() / "native_band_editor_test";
        std::filesystem::remove_all(folder);
        unit(folder);
        std::filesystem::remove_all(folder);
        std::cout << "band editor ok\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
