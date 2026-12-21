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
// Headless source-read counts and persistent detail compatibility.
#include "filters.hpp"
#include "tables.hpp"
#include <iostream>
#include <iterator>
using json=nlohmann::ordered_json;
using namespace t98::keytool;
int main(){try{
    auto request=json::parse(std::string(std::istreambuf_iterator<char>(std::cin),{}));
    const auto data=request["data"].get<std::string>();const auto layout=layout_for(data);
    RecordingFields fields(layout,{}, {},"");
    if(request.value("inventory",false))fields.refresh_recordings(list_files(layout.raw,".t98raw"),list_files(layout.edu,".jsonl"));
    json rows=json::array();
    for(const auto& p:request["paths"]){const auto path=p.get<std::string>();auto h=fields.header(path);const auto& s=fields.summary(path);
        rows.push_back({{"path",path},{"header",{{"ok",h.ok},{"freq",h.freq_hz?json(*h.freq_hz):json(nullptr)},{"csm",h.csm?json(*h.csm):json(nullptr)},{"secret",h.secret?json(*h.secret):json(nullptr)}}},{"summary",s?s->to_json():json(nullptr)}});}
    fields.flush_index();std::cout<<json{{"ok",true},{"rows",rows},{"stats",fields.index_stats()}}.dump()<<std::endl;
}catch(const std::exception& e){std::cout<<json{{"ok",false},{"error",e.what()}}.dump()<<std::endl;return 1;}}
