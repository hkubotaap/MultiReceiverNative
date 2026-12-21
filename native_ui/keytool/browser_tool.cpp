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
// keytool_browser: stdin {"data", "query": {...}, "remove": [path]|null, "fake_recycle": true} -> the final snapshot of a RecordingBrowser: the rows, the dates, the error text.
// tests/test_keytool_browser_native.py compares the rows with what key_tool.py's list shows.
#include <chrono>
#include <filesystem>
#include <iostream>
#include <iterator>
#include <thread>

#include "browser.hpp"
#include "permit_list_filter.hpp"
#include "json.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98::keytool;

namespace {
json rows_json(const Snapshot& s) {
    json rows = json::array();
    if (s.rows) for (const auto& r : *s.rows) rows.push_back({{"path", r.path}, {"cells", r.cells}, {"color", r.color}});
    return rows;
}
Snapshot wait_done(RecordingBrowser& browser, std::uint64_t at_least) {
    for (int i = 0; i < 6000; ++i) {
        const Snapshot s = browser.snapshot();
        if (s.generation >= at_least && !s.busy && s.rows) return s;
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    throw std::runtime_error("the listing did not finish");
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        if (request.contains("permit_search_cases")) {
            json result = json::array();
            for (const auto& item : request["permit_search_cases"]) {
                result.push_back(permit_list_matches(item["cells"].get<std::array<std::string, 10>>(), item.value("search", ""), item.value("column", -1), item.value("secret", 0), item.value("alias", 0)));
            }
            std::cout << json{{"ok", true}, {"matches", result}}.dump() << std::endl;
            return 0;
        }
        if (request.contains("scroll_cases")) {
            json result = json::array();
            for (const auto& item : request["scroll_cases"]) {
                std::vector<Row> before, after;
                for (const auto& path : item["before"]) before.push_back({path.get<std::string>(), {}, ""});
                for (const auto& path : item["after"]) after.push_back({path.get<std::string>(), {}, ""});
                result.push_back(anchored_recording_scroll(before, after, item["scroll"].get<float>(), item["height"].get<float>()));
            }
            std::cout << json{{"ok", true}, {"scroll", result}}.dump() << std::endl;
            return 0;
        }
        RecordingBrowser browser(request["data"].get<std::string>());
        if (request.value("fake_recycle", false)) browser.recycler = [](const std::vector<std::string>& paths) { for (const auto& p : paths) { std::error_code ec; std::filesystem::remove(t98::P(p), ec); } return 0; };
        auto parse_query=[](const json& j){
            Query q;
            q.date = j.value("date", "");
            q.hide_low = j.value("hide_low", false);
            q.crc_min = j.value("crc_min", 60);
            q.crc_max = j.value("crc_max", 100);
            q.keep_unknown = j.value("keep_unknown", true);
            q.sort_column = j.value("sort", "time");
            q.descending = j.value("descending", true);
            q.filters = deserialize_filters(j);
            return q;
        };
        Query q=parse_query(request["query"]);
        const auto started = std::chrono::steady_clock::now();
        browser.request(q);
        json early=nullptr;
        if(request.contains("early_info")){
            const auto path=request["early_info"].get<std::string>();auto begin=std::chrono::steady_clock::now();
            browser.request_info(path);
            for(int i=0;i<1000&&browser.info(path).empty();++i)std::this_thread::sleep_for(std::chrono::milliseconds(10));
            early={{"text",browser.info(path)},{"list_busy",browser.snapshot().busy},{"ms",std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count()}};
        }
        Snapshot s = wait_done(browser, 1);
        json out = {{"ok", true}, {"rows", rows_json(s)}, {"dates", s.dates}, {"error", s.error}};
        out["elapsed_ms"] = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
        if(!early.is_null())out["early_info"]=early;
        if (request.contains("repeat")) {
            out["repeat_ms"] = json::array();
            for (int i = 0; i < request["repeat"].get<int>(); ++i) {
                const auto begin = std::chrono::steady_clock::now();
                browser.request(q,!request.value("cached_repeat",false));
                s = wait_done(browser, s.generation + 1);
                if (rows_json(s) != out["rows"]) throw std::runtime_error("repeated listing changed its rows");
                out["repeat_ms"].push_back(std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - begin).count());
            }
        }
        if(request.contains("cached_queries")){
            out["cached_queries"]=json::array();
            for(const auto& item:request["cached_queries"]){
                const auto start=std::chrono::steady_clock::now();
                browser.request(parse_query(item),false);
                s=wait_done(browser,s.generation+1);
                out["cached_queries"].push_back({{"rows",rows_json(s)},{"elapsed_ms",std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count()}});
            }
        }
        if (request.contains("relist_changes")) {
            for (const auto& item : request["relist_changes"]) {
                const auto destination = t98::P(item["to"].get<std::string>());
                if (item.contains("from")) std::filesystem::copy_file(t98::P(item["from"].get<std::string>()), destination, std::filesystem::copy_options::overwrite_existing);
                else std::filesystem::remove(destination);
            }
            browser.request(q);
            out["relisted"] = rows_json(wait_done(browser, s.generation + 1));
            RecordingBrowser fresh(request["data"].get<std::string>());
            fresh.request(q);
            out["fresh_relisted"] = rows_json(wait_done(fresh, 1));
        }
        if (request.contains("remove") && !request["remove"].is_null()) {
            std::vector<std::string> paths;
            for (const auto& p : request["remove"]) paths.push_back(p.get<std::string>());
            browser.remove(paths);
            std::this_thread::sleep_for(std::chrono::milliseconds(300));
            browser.request(q);
            s = wait_done(browser, 2);
            out["after"] = rows_json(s);
            out["deleted"] = s.deleted;
            out["error"] = s.error;
        }
        if (request.contains("live_add")||request.contains("live_edu_update")) {   // new recordings appear while the list is open: copy them in, and let the live update find them
            browser.request_values("csm");
            for (int i = 0; i < 1500 && browser.values("csm").empty(); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(10));
            out["candidates_before_live"] = browser.values("csm").size();
            const auto before = s.version;
            for (const auto& item : request.value("live_add",json::array())) {
                std::error_code ec;
                std::filesystem::create_directories(t98::P(item["to"].get<std::string>()).parent_path(), ec);
                std::filesystem::copy_file(t98::P(item["from"].get<std::string>()), t98::P(item["to"].get<std::string>()), std::filesystem::copy_options::overwrite_existing, ec);
                if (item.contains("edu_from")) {
                    std::filesystem::create_directories(t98::P(item["edu_to"].get<std::string>()).parent_path(), ec);
                    std::filesystem::copy_file(t98::P(item["edu_from"].get<std::string>()), t98::P(item["edu_to"].get<std::string>()), std::filesystem::copy_options::overwrite_existing, ec);
                }
            }
            for(const auto& item:request.value("live_edu_update",json::array()))
                std::filesystem::copy_file(t98::P(item["from"].get<std::string>()),t98::P(item["to"].get<std::string>()),std::filesystem::copy_options::overwrite_existing);
            browser.request_live();
            for (int i = 0; i < 1000 && browser.snapshot().version == before; ++i) { std::this_thread::sleep_for(std::chrono::milliseconds(10)); browser.request_live(); }
            const Snapshot live = browser.snapshot();
            out["candidates_after_live"] = browser.values("csm").size();
            out["live"] = rows_json(live);
            out["live_busy_seen"] = live.busy;
            out["live_version"] = live.version - before;
            RecordingBrowser fresh(request["data"].get<std::string>());   // the same listing from scratch
            fresh.request(q);
            out["fresh"] = rows_json(wait_done(fresh, 1));
        }
        if (request.contains("values")) {
            json all = json::object();
            for (const auto& field : request["values"]) {
                browser.request_values(field.get<std::string>());
                for (int i = 0; i < 1500 && browser.values(field.get<std::string>()).empty(); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(10));
                json list = json::array();
                for (const auto& v : browser.values(field.get<std::string>())) list.push_back({v.value.to_json(), v.label, v.count});
                all[field.get<std::string>()] = list;
            }
            out["values"] = all;
        }
        if (request.contains("info")) {
            browser.request_info(request["info"].get<std::string>());
            for (int i = 0; i < 500 && browser.info(request["info"].get<std::string>()).empty(); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(10));
            out["info"] = browser.info(request["info"].get<std::string>());
        }
        std::cout << out.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
