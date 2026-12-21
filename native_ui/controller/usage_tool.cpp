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
// controller_usage: stdin {data_dir, enabled, notify_alerts, cooldown, restore, steps: [{op, ...}]} -> {ok, steps: [...], state: {...}}.
// ops: feed {now, columns: [{channel_id, number, group, frequency_hz|null}], channels: {id: {rx_status, audio_status, csm, sacch, crc_percent,
// secret_key, secret_status, signal_db, reception_quality}}}, finish, enable {value}, reload, changed {now}.
// tests/test_controller_usage.py compares it with app/usage_recorder.UsageRecorder.
#include <cmath>
#include <iostream>
#include <iterator>

#include "usage_feed.hpp"
#include "usage_monitor.hpp"
#include "usage_session.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

namespace {

json call_json(const CallRecord& c) {
    json r = json::array();
    json reception = nullptr;
    if (c.reception) { reception = json::array(); for (auto v : *c.reception) reception.push_back(v); }
    return {{"channel_id", c.channel_id}, {"label", c.channel_label},
            {"frequency_hz", c.frequency_hz ? json(*c.frequency_hz) : json(nullptr)}, {"started", c.started}, {"last_open", c.last_open},
            {"csm", c.csm ? json(*c.csm) : json(nullptr)}, {"user_code", c.user_code ? json(*c.user_code) : json(nullptr)},
            {"encrypted", c.encrypted ? json(*c.encrypted) : json(nullptr)}, {"key", c.key ? json(*c.key) : json(nullptr)},
            {"verdict", verdict_name(c.verdict)}, {"reasons", c.reasons}, {"rule_note", c.rule_note}, {"ended", c.ended},
            {"alerted", c.alerted}, {"key_estimated", c.key_estimated}, {"data", c.data}, {"level_sum", c.level_sum},
            {"level_count", c.level_count}, {"crc_sum", c.crc_sum}, {"crc_count", c.crc_count}, {"reception", reception}};
}

ChannelView view_from(int id, const nlohmann::json& v) {
    ChannelView view;
    view.channel_id = id;
    auto take = [&](const char* key, nlohmann::json& into) { if (v.contains(key)) into = v[key]; };
    take("rx_status", view.rx_status);
    take("audio_status", view.audio_status);
    take("secret_status", view.secret_status);
    take("secret_key", view.secret_key);
    take("csm", view.csm);
    take("sacch", view.sacch);
    take("crc_percent", view.crc_percent);
    take("signal_db", view.signal_db);
    take("reception_quality", view.reception_quality);
    return view;
}

std::vector<UsageColumn> columns_from(const nlohmann::json& list) {
    std::vector<UsageColumn> columns;
    for (const auto& c : list) {
        UsageColumn column;
        column.channel_id = c["channel_id"].get<int>();
        column.number = c["number"].get<int>();
        column.group = c["group"].get<std::string>();
        if (!c["frequency_hz"].is_null()) column.frequency_hz = c["frequency_hz"].get<double>();
        columns.push_back(column);
    }
    return columns;
}

json calls_json(const std::vector<CallRecord>& calls) {
    json out = json::array();
    for (const auto& c : calls) out.push_back(call_json(c));
    return out;
}

}  // namespace

int main() {
    try {
        const nlohmann::json request = nlohmann::json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string data_dir = request["data_dir"].get<std::string>();
        std::vector<std::pair<std::string, std::string>> notices;
        UsageRecorder recorder([&] { return data_dir; }, [&](const std::string& title, const std::string& body) { notices.emplace_back(title, body); },
                               request.value("enabled", true), request.value("notify_alerts", true), request.value("cooldown", 10));
        nlohmann::json last_status;
        DqpskActivity dqpsk_activity;
        ChannelLevels channel_levels;
        recorder.load_rules();
        if (request.value("restore", false)) recorder.restore_history();
        std::vector<UsageColumn> last_columns;
        UsageSession session(recorder);
        session.columns = [&] { return last_columns; };
        session.bands = [] { return load_bands(""); };
        json steps = json::array();
        for (const auto& step : request["steps"]) {
            const std::string op = step["op"].get<std::string>();
            notices.clear();
            json out = {{"op", op}};
            if (op == "feed") {
                const std::vector<UsageColumn> columns = columns_from(step["columns"]);
                last_columns = columns;
                std::map<int, ChannelView> channels;
                for (const auto& [id, v] : step["channels"].items()) channels[std::stoi(id)] = view_from(std::stoi(id), v);
                out["alerts"] = calls_json(recorder.feed(channels, columns, step["now"].get<double>(), step.value("receiving", true)));
            } else if (op == "status") {
                out["status"] = session.status(step["now"].get<double>(), step["mono"].get<double>());
                last_status = nlohmann::json::parse(out["status"].dump());
            } else if (op == "find_recording") {
                CallRecord call;
                call.data = step["data"].get<bool>();
                if (!step["frequency_hz"].is_null()) call.frequency_hz = step["frequency_hz"].get<double>();
                call.started = step["started"].get<double>();
                call.last_open = step["last_open"].get<double>();
                out["path"] = UsageSession::find_recording(step["dir"].get<std::string>(), call);
            } else if (op == "select_rows") {
                nlohmann::json ids = nlohmann::json::array();
                if (!last_status.is_null()) {
                    nlohmann::json rows = nlohmann::json::array();
                    for (const char* key : {"live_calls", "history"})
                        if (last_status.contains(key)) for (const auto& row : last_status[key]) rows.push_back(row);
                    for (const auto& position : step["positions"]) if (position.get<std::size_t>() < rows.size()) ids.push_back(rows[position.get<std::size_t>()]["id"]);
                }
                session.apply("usage_select", nlohmann::json{{"ids", ids}});
            } else if (op == "request") {
                try {
                    nlohmann::json request = nlohmann::json::parse(step["request"].dump());
                    if (request.contains("position")) {   // a row of the last status, by position
                        nlohmann::json rows = nlohmann::json::array();
                        for (const char* key : {"live_calls", "history"})
                            if (!last_status.is_null() && last_status.contains(key)) for (const auto& row : last_status[key]) rows.push_back(row);
                        const long long position = request["position"].get<long long>();
                        request.erase("position");
                        request["id"] = position >= 0 && position < static_cast<long long>(rows.size()) ? rows[static_cast<std::size_t>(position)]["id"] : nlohmann::json(-1);
                    }
                    out["handled"] = session.apply(request["action"].get<std::string>(), request);
                    out["error"] = nullptr;
                } catch (const UsageError& e) { out["error"] = e.what(); }
                out["message"] = session.message;
            } else if (op == "feed_raw") {
                // Controller._feed_usage: the aggregator's views, DQPSK targets and spectrum fold into the timeline
                const auto columns = columns_from(step["columns"]);
                last_columns = columns;
                Aggregator aggregator;
                for (const auto& [id, v] : step["channels"].items()) aggregator.channels[std::stoi(id)] = view_from(std::stoi(id), v);
                for (const auto& pair : step["dqpsk"]) aggregator.dqpsk.emplace_back(pair[0], pair[1]);
                aggregator.spectrum = step["spectrum"];
                const auto timeline = usage_timeline(aggregator.channels, columns, dqpsk_activity, channel_levels, aggregator, step["mono"].get<double>());
                out["alerts"] = calls_json(recorder.feed(timeline, columns, step["now"].get<double>(), step.value("receiving", true)));
            } else if (op == "finish") {
                out["ended"] = calls_json(recorder.finish_live_calls());
            } else if (op == "enable") {
                out["changed"] = recorder.set_enabled(step["value"].get<bool>());
            } else if (op == "reload") {
                std::vector<std::string> errors;
                std::vector<int> changed;
                const auto count = recorder.load_rules(&errors, &changed);
                out["rules"] = count;
                out["errors"] = errors;
                out["changed"] = changed.size();
            } else if (op == "loads") {
                json loads = json::array();
                for (const auto& l : recorder.tracker.loads(step["now"].get<double>(), step["window"].get<int>())) {
                    json minutes = json::array();
                    for (double v : l.minutes) minutes.push_back(std::isnan(v) ? json(nullptr) : json(v));
                    loads.push_back({{"channel_id", l.channel_id}, {"now", l.now}, {"average", l.average}, {"peak", l.peak}, {"low", l.low},
                                     {"peak_minute", l.peak_minute ? json(*l.peak_minute) : json(nullptr)}, {"calls", l.calls}, {"noise", l.noise},
                                     {"minutes", minutes}});
                }
                out["loads"] = loads;
                json labels = json::object();
                for (const auto& [id, label] : recorder.labels) labels[std::to_string(id)] = label;
                out["labels"] = labels;
                out["open"] = std::vector<int>(recorder.open_ids.begin(), recorder.open_ids.end());
            } else if (op == "save_state") {
                recorder.save_state();
            } else if (op == "changed") {
                out["value"] = recorder.rules_file_changed(step["now"].get<double>());
            }
            json notes = json::array();
            for (const auto& [title, body] : notices) notes.push_back({{"title", title}, {"body", body}});
            out["notices"] = notes;
            steps.push_back(out);
        }
        std::vector<CallRecord> live, history;
        for (const auto* c : recorder.monitor.live()) live.push_back(*c);
        for (const auto* c : recorder.monitor.history()) history.push_back(*c);
        json counts = json::object();
        for (const auto& [verdict, n] : recorder.monitor.counts()) counts[verdict_name(verdict)] = n;
        json stats = json::object();
        for (const auto& [csm, entry] : recorder.stats.calls) stats[csm] = {entry.first, entry.second};
        json aliases = json::object();
        for (const auto& [csm, alias] : recorder.aliases) aliases[csm] = alias;
        std::cout << json{{"ok", true}, {"steps", steps},
                          {"state", {{"live", calls_json(live)}, {"history", calls_json(history)}, {"counts", counts}, {"stats", stats},
                                     {"aliases", aliases}, {"noise_total", recorder.monitor.noise_total}}}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
