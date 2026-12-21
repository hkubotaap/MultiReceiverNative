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
// controller_gain_compare: stdin {ops: [...]} -> {ok, results}. Ops: parse {text, dwell_min, rounds}, run {text, dwell, rounds, steps: [{now, wall, floor}|{stop, wall}]},
// analyze {data_dir, windows: [{auto, gain_db, start, end, floors}], folder, message}. tests/test_controller_gain_compare.py compares it with app/gain_compare.py.
#include <iostream>
#include <iterator>

#include "gain_compare.hpp"

using json = nlohmann::ordered_json;
using namespace t98::gain_compare;

namespace {
json optional_json(const std::optional<double>& v) { return v ? json(*v) : json(nullptr); }
json result_json(const SettingResult& r) {
    return {{"label", r.label}, {"calls", r.calls}, {"level_db", optional_json(r.level_db)}, {"loss_median", optional_json(r.loss_median)}, {"loss_mean", optional_json(r.loss_mean)},
            {"crc_mean", optional_json(r.crc_mean)}, {"weak_share", optional_json(r.weak_share)}, {"floor_dbfs", optional_json(r.floor_dbfs)}, {"paired_csms", r.paired_csms},
            {"paired_loss_diff", optional_json(r.paired_loss_diff)}};
}
json windows_json(const std::vector<Window>& windows) {
    json out = json::array();
    for (const auto& w : windows) out.push_back({{"label", w.setting.label()}, {"start", w.start}, {"end", w.end}, {"floors", w.floors}});
    return out;
}
}  // namespace

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        json results = json::array();
        for (const auto& op : request["ops"]) {
            const std::string name = op["op"].get<std::string>();
            json out = {{"op", name}};
            if (name == "parse") {
                const std::string text = op["text"].get<std::string>();
                try {
                    json labels = json::array();
                    for (const auto& s : parse_settings(text)) labels.push_back(s.label());
                    out["labels"] = labels;
                } catch (const std::invalid_argument&) { out["labels"] = nullptr; }
                out["total"] = total_text(text, op["dwell_min"].get<int>(), op["rounds"].get<int>());
                try { out["checked"] = check_start(text).size(); out["error"] = nullptr; } catch (const std::invalid_argument& e) { out["error"] = e.what(); }
            } else if (name == "run") {
                Run run(check_start(op["text"].get<std::string>()), op["dwell"].get<double>(), op["rounds"].get<int>());
                json steps = json::array();
                for (const auto& step : op["steps"]) {
                    json entry = json::object();
                    if (step.contains("stop")) run.stop(step["wall"].get<double>());
                    else {
                        const auto applied = run.tick(step["now"].get<double>(), step["wall"].get<double>(), step["floor"].is_null() ? std::nullopt : std::optional<double>(step["floor"].get<double>()));
                        entry["applied"] = applied ? json(applied->label()) : json(nullptr);
                        entry["remaining"] = run.remaining(step["now"].get<double>());
                        entry["progress"] = run.current() ? json(progress_text(run, step["now"].get<double>())) : json(nullptr);
                    }
                    entry["finished"] = run.finished();
                    steps.push_back(entry);
                }
                out["steps"] = steps;
                out["windows"] = windows_json(run.windows);
            } else if (name == "analyze") {
                std::vector<Window> windows;
                for (const auto& w : op["windows"]) windows.push_back({{w["auto"].get<bool>(), w["gain_db"].get<double>()}, w["start"].get<double>(), w["end"].get<double>(), w["floors"].get<std::vector<double>>()});
                const auto analysed = analyze(op["data_dir"].get<std::string>(), windows);
                json rows = json::array(), list = json::array();
                for (const auto& r : analysed) list.push_back(result_json(r));
                for (const auto& row : result_rows(analysed)) rows.push_back(row);
                const std::string path = save_results(op["folder"].get<std::string>(), windows, analysed);
                out["results"] = list;
                out["rows"] = rows;
                const auto best = best_index(analysed);
                out["best"] = best ? json(*best) : json(nullptr);
                out["summary"] = summary_text(op["message"].get<std::string>(), analysed, "@PATH@");
                out["saved"] = !path.empty();
                out["saved_path"] = path;
            }
            results.push_back(out);
        }
        std::cout << json{{"ok", true}, {"results", results}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
