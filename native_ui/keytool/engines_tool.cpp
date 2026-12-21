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
// Headless selection/persistence and worker transport test; never opens audio hardware.
#include "playback_engines.hpp"
#include <iostream>
#include <fstream>
#include <iterator>
#include <chrono>
#include <filesystem>
using json=nlohmann::ordered_json;
using namespace t98::keytool;
int main(){try{
    auto req=json::parse(std::string(std::istreambuf_iterator<char>(std::cin),{}));PlaybackEngines selected;
    auto config=req.value("config",json::object());selected.restore(config);selected.save(config);
    auto options=selected.apply(req.value("options",json::object()));
    json out={{"ok",true},{"config",config},{"options",options},{"worker",engine_worker_required(req.value("codec",std::string("ambe2")),options)}};
    if(req.contains("raw")){
        auto start=std::chrono::steady_clock::now();size_t samples=0,pieces=0;
        std::ofstream pcm(std::filesystem::u8path(req["out"].get<std::string>()),std::ios::binary);
        auto current=[&]{return std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count()<req.value("cancel_after",120.);};
        render_engine_worker(req["repo"],req["raw"],req.value("edu",std::string()),req.value("key",0LL),options,req.value("secret",false),current,
            [&](std::vector<int16_t> x){pcm.write(reinterpret_cast<const char*>(x.data()),x.size()*2);samples+=x.size();++pieces;});
        out["samples"]=samples;out["pieces"]=pieces;out["cancelled"]=!current();
    }
    std::cout<<out.dump()<<std::endl;
}catch(const std::exception& e){std::cout<<json{{"ok",false},{"error",e.what()}}.dump()<<std::endl;return 1;}}
