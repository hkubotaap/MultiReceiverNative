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
// controller_app_tool: runs the Controller against a recording fake stack. stdin: {"app_root", "distribution_root", "profile_directory", "settings_path",
// "audio_path", "accept": bool, "band_ok": bool, "views": [...], "requests": [...]} -> after each request the status, the fake's calls and the
// options the stack was created with.
#include <chrono>
#include <iostream>
#include <thread>
#include <iterator>

#include "controller_app.hpp"

using nlohmann::json;
using namespace t98;

namespace {

struct Log { json calls = json::array(); json options = json::array(); };

class FakePort : public StackPort {
public:
    FakePort(Log& log, bool accept, bool band_ok, std::vector<ProcessView> views, std::vector<std::string> args)
        : log_(log), accept_(accept), band_ok_(band_ok), views_(std::move(views)), args_(std::move(args)) { log_.calls.push_back(json::array({"created"})); }
    bool start(std::string*) override { log_.calls.push_back(json::array({"start"})); return true; }
    void poll(int) override {}
    void stop() override { log_.calls.push_back(json::array({"stop"})); }
    const std::string& exit_message() const override { return exit_; }
    std::vector<ProcessView> process_views() const override { return views_; }
    const Aggregator* aggregator() const override { return nullptr; }
    const std::vector<std::string>& backend_args() const override { return args_; }
    bool set_squelch(double v) override { log_.calls.push_back(json::array({"squelch", v})); return accept_; }
    bool set_gain(bool a, double g, bool h) override { log_.calls.push_back(json::array({"gain", a, g, h})); return accept_; }
    bool set_hackrf_gain(bool a, double l, double v, bool amp) override { log_.calls.push_back(json::array({"hackrf_gain", a, l, v, amp})); return accept_; }
    bool set_call_channels(const std::vector<double>& f, bool only) override { log_.calls.push_back(json::array({"call_channels", f, only})); return true; }
    bool set_correct_iq(bool on) override { log_.calls.push_back(json::array({"correct_iq", on})); return true; }
    bool set_freq_auto(bool on) override { log_.calls.push_back(json::array({"freq_auto", on})); return true; }
    bool set_auto_gain_options(bool hold, double max) override { log_.calls.push_back(json::array({"auto_gain_options", hold, max})); return true; }
    bool set_band(double c, long long n, const std::vector<std::string>& args) override {
        log_.calls.push_back(json::array({"band", c, n, args}));
        if (band_ok_) args_ = args;
        return band_ok_;
    }

private:
    Log& log_;
    bool accept_, band_ok_;
    std::vector<ProcessView> views_;
    std::vector<std::string> args_;
    std::string exit_;
};

// a recording follower: what the controller sent it, and calls / eye packets / a status it will hand over
class FakeFollower : public FollowerPort {
public:
    json sent = json::array();
    std::vector<json> calls;
    std::vector<std::string> eye;
    std::optional<json> current;
    long count = 0;
    long send(json request) override { request["serial"] = ++serial_; sent.push_back(request); return serial_; }
    std::optional<json> status() override { return current; }
    long status_count() override { return count; }
    void feed_packet(const std::string&) override { ++packets; }
    void feed_processes(const json& views) override { sent.push_back(json{{"feed_processes", views}}); }
    std::vector<json> take_calls() override { auto out = calls; calls.clear(); return out; }
    std::vector<std::string> take_eye_packets() override { auto out = eye; eye.clear(); return out; }
    long packets = 0;
private:
    long serial_ = 0;
};

}  // namespace

static nlohmann::ordered_json ControllerDefaultVocoders() { return t98::Controller::default_vocoders_for_test(); }

int main() {
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        Log log;
        ControllerOptions options;
        options.app_root = request["app_root"];
        options.distribution_root = request["distribution_root"];
        options.profile_directory = request["profile_directory"];
        options.settings_path = request["settings_path"];
        options.custom_bands = request.value("custom_bands", std::string());
        options.key_tool_hook = [](const std::string&, const std::string&) {};   // never start a real tool
        if (request.contains("radio")) {
            options.radio_service_command = request["radio"]["command"].get<std::vector<std::string>>();
            for (const auto& [name, value] : request["radio"]["environment"].items()) options.radio_service_environment.emplace_back(name, value.get<std::string>());
        }
        options.detect_sync = true;
        options.vocoder_hook = [request] { return request.contains("vocoders") ? nlohmann::ordered_json::parse(request["vocoders"].dump()) : ControllerDefaultVocoders(); };
        options.detect_hook = [request] {
            DetectResult result;
            if (!request.contains("detect")) return DetectResult{};
            const auto& d = request["detect"];
            result.loaded = d["loaded"].get<bool>();
            result.error = d["error"].get<std::string>();
            for (const auto& item : d["devices"]) result.devices.push_back({item["driver"].get<std::string>(), item["label"].get<std::string>(), item["serial"].get<std::string>()});
            return result;
        };
        options.fake_recycle = true;   // the data cleanup deletes instead of using the recycle bin
        options.audio_path = request["audio_path"];
        options.sleep_supported = false;
        const bool accept = request.value("accept", true), band_ok = request.value("band_ok", true);
        std::vector<ProcessView> views;
        for (const auto& v : request.value("views", json::array())) {
            ProcessView view;
            view.name = v["name"]; view.state = v["state"]; view.detail = v["detail"]; view.script_name = v["script_name"];
            if (!v["pid"].is_null()) view.pid = v["pid"].get<int>();
            view.silent_seconds = v["silent_seconds"];
            views.push_back(view);
        }
        options.factory = [&](const StackOptions& stack) -> std::unique_ptr<StackPort> {
            json recorded{{"backend_args", stack.backend_args}, {"channel_count", stack.channel_count}, {"audio_args", stack.audio_args}};
            if (stack.rf_mode != "local") { recorded["rf_mode"] = stack.rf_mode; recorded["rf_token_set"] = !stack.rf_token.empty(); }
            log.options.push_back(recorded);
            return std::make_unique<FakePort>(log, accept, band_ok, views, stack.backend_args);
        };
        auto follower = std::make_shared<FakeFollower>();
        if (request.value("follower", false)) options.follower = follower;
        Controller controller(options);
        json steps = json::array();
        for (const auto& r : request["requests"]) {
            if (r.is_object() && r.contains("follower_status")) { follower->current = r["follower_status"]; ++follower->count; controller.poll(); }
            else if (r.is_object() && r.contains("follower_call")) { follower->calls.push_back(r["follower_call"]); controller.poll(); }
            else if (r.is_object() && r.contains("follower_eye")) { follower->eye.push_back(r["follower_eye"]); controller.poll(); }
            else if (r.is_object() && r.contains("poll")) controller.poll();
            else if (r.is_object() && r.contains("freq_estimate")) { controller.set_estimate_for_test(nlohmann::json::parse(r["freq_estimate"].dump())); }
            else if (r.is_object() && r.contains("compare_tick_offset")) { controller.compare_tick_for_test(r["compare_tick_offset"].get<double>()); }
            else if (r.is_object() && r.contains("sleep")) { std::this_thread::sleep_for(std::chrono::milliseconds(static_cast<int>(r["sleep"].get<double>() * 1000))); }
            else if (r.is_object() && r.contains("patrol_tick_offset")) { controller.patrol_tick_for_test(r["patrol_tick_offset"].get<double>()); }
            else {
                controller.handle(r);
                if (r.is_object() && r.contains("action") && r["action"].is_string() && r["action"].get<std::string>().compare(0, 6, "radio_") == 0) controller.radio_wait_for_test();
            }
            steps.push_back(json{{"status", controller.status()}, {"calls", log.calls}, {"options", log.options}, {"closed", controller.closed()},
                                 {"follower_sent", follower->sent}, {"eye", controller.published().eye.size()}});
        }
        std::cout << json{{"ok", true}, {"initial", steps}, {"token_length", static_cast<int>(controller.token().size())}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
    }
    return 0;
}
