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
// データ解析 (stage 4i-7): the dqpsk_view status key and its requests of core/ui/controller.py (_dqpsk_view_status, _dqpsk_view_tick, dqpsk_view / dqpsk_load /
// dqpsk_live / dqpsk_message). Members of Controller; replayed against the Python (tests/test_controller_app.py).
#include <algorithm>
#include <filesystem>

#include "controller_app.hpp"
#include "dqpsk_view.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;
namespace dv = dqpsk_view;

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}
}  // namespace

json Controller::dqpsk_view_status() const {
    if (!dqpsk_view_open_) return {{"open", false}};
    std::vector<json> states;
    if (dqpsk_session_) states.push_back(dqpsk_session_->second);
    else for (const auto& [frequency, state] : dqpsk_states_) states.push_back(state);
    json rows = json::array();
    for (const auto& state : states) {
        try { rows.push_back({{"values", dv::row_values(state)}, {"details", dv::details(state)}}); }
        catch (const std::exception&) { continue; }   // a state without a frequency is not shown
    }
    json messages = json::array();
    for (const auto& event : dqpsk_events_) messages.push_back(dv::message_label(event));
    const int message = dqpsk_message_;
    return {{"open", true}, {"title", dv::kTitle}, {"headers", dv::kHeaders}, {"note", dv::note()}, {"messages_tip", dv::kMessagesTip}, {"empty", dv::kEmptyText}, {"whole", dv::kWholeSession},
            {"saved", dqpsk_session_.has_value()}, {"mode", dqpsk_session_ ? json(dqpsk_session_->first) : json(dv::kLiveText)}, {"rows", rows}, {"messages", messages}, {"message", message},
            {"message_details", message >= 0 && message < static_cast<int>(dqpsk_events_.size()) ? dv::details(dqpsk_events_[message]) : std::string()}};
}

void Controller::dqpsk_view_tick(const Aggregator& aggregator, double now) {
    if (!dqpsk_view_open_ || now - dqpsk_published_ < 1.0) return;
    auto states = aggregator.dqpsk;
    if (states != dqpsk_states_) {
        dqpsk_states_ = std::move(states);
        dqpsk_published_ = now;
        if (!dqpsk_session_) publish_status();
    }
}

bool Controller::dqpsk_request(const std::string& action, const nlohmann::json& request) {
    if (action == "dqpsk_view") {
        const auto it = request.find("open");
        if (it == request.end() || !it->is_boolean()) throw std::runtime_error("Invalid data analysis request");
        if (!it->get<bool>()) {
            dqpsk_view_open_ = false;
        } else if (!dqpsk_view_open_) {
            dqpsk_view_open_ = true;
            dqpsk_session_.reset();
            dqpsk_events_.clear();
            dqpsk_message_ = -1;
        }
        return true;
    }
    if (action != "dqpsk_load" && action != "dqpsk_live" && action != "dqpsk_message") return false;
    if (!dqpsk_view_open_) throw std::runtime_error("解析画面が開いていません。");
    if (action == "dqpsk_load") {
        const auto path = request.find("path");
        if (path == request.end() || !path->is_string() || strip(path->get<std::string>()).empty()) throw std::runtime_error("Invalid session file");
        try {
            auto [state, events] = dv::load_session(path->get<std::string>());
            std::filesystem::path parent = P(path->get<std::string>()).parent_path();
            const std::string folder = parent.empty() ? std::string(".") : U(parent.make_preferred());
            dqpsk_session_ = std::make_pair(folder, json::parse(state.dump()));
            dqpsk_events_.clear();
            for (const auto& e : events) dqpsk_events_.push_back(json::parse(e.dump()));
            dqpsk_message_ = -1;
        } catch (const std::exception& e) {
            throw std::runtime_error(std::string("読み込み失敗: ") + e.what());
        }
    } else if (action == "dqpsk_live") {
        dqpsk_session_.reset();
        dqpsk_events_.clear();
        dqpsk_message_ = -1;
    } else {
        const auto index = request.find("index");
        if (index == request.end() || !index->is_number_integer() || index->get<long long>() < -1 || index->get<long long>() >= static_cast<long long>(dqpsk_events_.size())) throw std::runtime_error("Invalid message");
        dqpsk_message_ = static_cast<int>(index->get<long long>());
    }
    return true;
}

}  // namespace t98
