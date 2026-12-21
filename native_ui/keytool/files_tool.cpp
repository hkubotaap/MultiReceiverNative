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
// keytool_files: stdin {"data": dir, "list": [[root, ext]], "headers": [path], "durations": [size], "files": [raw], "names": [text], "delete": [raw], "locked": [path]}
// -> the same answers as key_tool.py's file functions. "delete" removes the files for real (a fake recycle bin) except the "locked" ones. tests/test_keytool_files_native.py.
#include <filesystem>
#include <iostream>
#include <iterator>
#include <set>

#include "json.hpp"
#include "recording_files.hpp"
#include "u8fs.hpp"

using nlohmann::json;
using namespace t98::keytool;

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const Layout layout = layout_for(request["data"].get<std::string>());
        json out = json::object();
        if (request.contains("list")) {
            json lists = json::array();
            for (const auto& item : request["list"]) {
                json rows = json::array();
                for (const auto& f : list_files(item[0].get<std::string>(), item[1].get<std::string>())) rows.push_back({f.path, f.size, f.mtime_ns});
                lists.push_back(rows);
            }
            out["list"] = lists;
        }
        if (request.contains("headers")) {
            json rows = json::array();
            for (const auto& path : request["headers"]) {
                const HeaderInfo h = read_header_info(path.get<std::string>());
                rows.push_back(h.ok ? json::array({*h.freq_hz, *h.csm, h.secret ? json(*h.secret) : json(nullptr)}) : json::array({nullptr, nullptr, nullptr}));
            }
            out["headers"] = rows;
        }
        if (request.contains("durations")) {
            json rows = json::array();
            for (const auto& size : request["durations"]) { const auto d = raw_duration_from_size(size.get<std::int64_t>()); rows.push_back(d ? json(*d) : json(nullptr)); }
            out["durations"] = rows;
        }
        if (request.contains("files")) {
            json rows = json::array();
            for (const auto& raw : request["files"]) rows.push_back(recording_files(layout, raw.get<std::string>()));
            out["files"] = rows;
        }
        if (request.contains("names")) {
            json rows = json::array();
            for (const auto& name : request["names"]) rows.push_back({name_date(name.get<std::string>()), day_folder(name.get<std::string>()), recording_base(name.get<std::string>()), file_name(name.get<std::string>())});
            out["names"] = rows;
        }
        if (request.contains("delete")) {
            std::set<std::string> locked;
            if (request.contains("locked")) for (const auto& l : request["locked"]) locked.insert(l.get<std::string>());
            std::vector<std::string> raws;
            for (const auto& r : request["delete"]) raws.push_back(r.get<std::string>());
            const auto result = delete_recordings(layout, raws, [&](const std::vector<std::string>& paths) {
                for (const auto& p : paths) if (!locked.count(p)) { std::error_code ec; std::filesystem::remove(t98::P(p), ec); }
                return 5;
            });
            json errors = json::array();
            for (const auto& e : result.errors) errors.push_back({e.first, e.second});
            out["delete"] = {{"moved", result.moved}, {"errors", errors}};
        }
        std::cout << json{{"ok", true}, {"result", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
