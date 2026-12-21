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
// ラジオベンチ (stage 5 prep): the radio_bench status key and the radio_bench_view / radio_bench_refresh / radio_setting / radio_meter / radio_test requests of
// core/ui/controller.py. The native PortAudio helper lives while the tab is open
// and this only passes the requests on. Members of Controller.
#include <windows.h>

#include <algorithm>
#include <filesystem>

#include "audio_settings.hpp"
#include "controller_app.hpp"
#include "radio_service.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;
namespace fs = std::filesystem;
}  // namespace

json Controller::radio_values() const {
    json values = audio_->values();
    json frequencies = json::object();
    for (const auto& [slot, frequency] : slot_frequency_) frequencies[std::to_string(slot)] = frequency;
    values["frequencies"] = frequencies;
    json labels = json::object();
    for (const auto& [slot, label] : labels_) labels[std::to_string(slot)] = label;
    values["labels"] = labels;
    return values;
}

bool Controller::radio_start_service() {
    if (radio_ && radio_->alive()) return true;
    radio_.reset();
    std::string why;
    std::wstring program;
    std::vector<std::wstring> args;
    std::vector<std::pair<std::wstring, std::wstring>> environment;
    if (options_.radio_service_command.empty()) {
        const auto root = P(options_.app_root).parent_path();
        program = (root / "native_ui" / "bin" / "radio_bench_native.exe").wstring();
        args = {(root / "python" / "Lib" / "site-packages" / "_sounddevice_data" / "portaudio-binaries" / "libportaudio64bit.dll").wstring()};
    } else {
        program = P(options_.radio_service_command[0]).wstring();
        for (std::size_t i = 1; i < options_.radio_service_command.size(); ++i) args.push_back(P(options_.radio_service_command[i]).wstring());
        for (const auto& [name, value] : options_.radio_service_environment) environment.emplace_back(P(name).wstring(), P(value).wstring());
    }
    radio_ = RadioService::start(program, args, P(options_.app_root).wstring(), environment, &why);
    if (!radio_) { message_ = "ラジオベンチを起動できません: " + why; return false; }
    return true;
}

// one request to the helper: the status it answers with replaces ours; a refusal becomes the error
json Controller::radio_call(json request, json* reply_out) {
    if (!radio_start_service()) throw std::runtime_error(message_);
    request["values"] = radio_values();
    radio_values_sent_ = request["values"].dump();
    const auto reply = radio_->call(nlohmann::json::parse(request.dump()), 20000);
    if (!reply) { radio_.reset(); radio_status_ = {{"open", false}}; throw std::runtime_error("ラジオベンチが応答しません。"); }
    const json answer = json::parse(reply->dump());
    if (answer.contains("status")) radio_status_ = answer["status"];
    if (!answer["ok"].get<bool>()) throw std::runtime_error(answer.value("error", std::string("Invalid radio request")));
    if (reply_out) *reply_out = answer;
    return answer;
}

// the tab's lists name the channels and the stored devices: ask again when what they are built from changed
void Controller::radio_refresh() {
    if (!radio_ || !radio_status_.value("open", false) || radio_values().dump() == radio_values_sent_) return;
    try { radio_call({{"op", "status"}}); } catch (const std::exception&) {}
}

void Controller::radio_tick() {
    if (!radio_) return;
    bool changed = false;
    for (const auto& event : radio_->take_events()) {
        if (event.contains("event") && event["event"] == "status" && event.contains("status")) { radio_status_ = json::parse(event["status"].dump()); changed = true; }
    }
    if (!radio_->alive() && radio_status_.value("open", false)) { radio_.reset(); radio_status_ = {{"open", false}}; changed = true; }
    if (changed) publish_status();
}

void Controller::radio_wait_for_test() {
    for (int i = 0; i < 150 && radio_ && !(radio_status_.value("open", false)); ++i) { Sleep(20); radio_tick(); }
}

bool Controller::radio_request(const std::string& action, const nlohmann::json& request) {
    auto field = [&](const char* name) -> nlohmann::json { const auto it = request.find(name); return it == request.end() ? nlohmann::json(nullptr) : *it; };
    if (action == "radio_bench_view") {
        const auto open = field("open");
        if (!open.is_boolean()) throw std::runtime_error("Invalid radio bench request");
        if (open.get<bool>()) {
            if (!radio_status_.value("open", false) && !radio_status_.value("loading", false)) radio_call({{"op", "view"}, {"open", true}});
        } else if (radio_) {
            radio_call({{"op", "view"}, {"open", false}});
            radio_->stop();
            radio_.reset();
            radio_status_ = {{"open", false}};
        }
    } else if (action == "radio_bench_refresh") {
        radio_call({{"op", "devices"}});
    } else if (action == "radio_setting") {
        json reply;
        radio_call({{"op", "setting"}, {"request", json::parse(request.dump())}}, &reply);
        if (reply.contains("audio") && reply["audio"].is_object() && !reply["audio"].empty()) {
            audio_->update(reply["audio"]);
            radio_call({{"op", "status"}});   // the status with the stored values
        }
    } else if (action == "radio_meter") {
        radio_call({{"op", "meter"}, {"on", json::parse(field("on").dump())}});
    } else if (action == "radio_test") {
        radio_call({{"op", "test"}, {"request", json::parse(request.dump())}});
    } else {
        return false;
    }
    return true;
}

}  // namespace t98
