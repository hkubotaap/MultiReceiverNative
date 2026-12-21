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
// 記録確認ツールの起動 (stage 5 prep): key_tool / open_recording and the resident tool started with the controller (core/ui/controller.py
// _key_tool_process, _key_tool_starting, start_background_key_tool, _launch_key_tool). Members of Controller.
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <windows.h>

#include "audio_settings.hpp"
#include "controller_app.hpp"
#include "key_tool.hpp"
#include "process.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
namespace fs = std::filesystem;

double steady() { using namespace std::chrono; return duration<double>(steady_clock::now().time_since_epoch()).count(); }
constexpr double kStartupSeconds = 20.0;   // a tool this young is still opening its window and its instance port

std::string file_name(const std::string& path) { return U(P(path).filename()); }
}  // namespace

nlohmann::ordered_json Controller::web_server_status() const {
    HANDLE event=OpenEventW(SYNCHRONIZE,FALSE,L"Local\\T98WebAudioStop-9860");
    const bool running=event&&WaitForSingleObject(event,0)==WAIT_TIMEOUT;
    const bool stopping=event&&!running;
    if(event)CloseHandle(event);
    const auto exit=web_server_?web_server_->poll():std::optional<int>();
    const bool child=web_server_&&!exit;
    const std::string error=exit&&*exit!=0?web_server_->log_tail():std::string();
    const auto exe=P(options_.app_root).parent_path()/"native_ui"/"bin"/"web_receiver_native.exe";
    return {{"running",running},{"starting",child&&!event},{"stopping",stopping},{"available",fs::exists(exe)},
            {"url","http://127.0.0.1:9860/"},{"port",9860},{"error",error}};
}

bool Controller::web_server_request(const std::string& action) {
    if(action!="web_server_start"&&action!="web_server_stop")return false;
    if(action=="web_server_stop"){
        HANDLE event=OpenEventW(EVENT_MODIFY_STATE,FALSE,L"Local\\T98WebAudioStop-9860");
        if(!event){message_="Web記録確認サーバーは停止中です。起動直後の場合は少し待ってください。";return true;}
        const bool ok=SetEvent(event)!=FALSE;CloseHandle(event);
        if(!ok)throw std::runtime_error("Web記録確認サーバーの停止要求に失敗しました。");
        message_="Web記録確認サーバーを停止しています。";return true;
    }
    const auto status=web_server_status();
    if(status["running"].get<bool>()||status["starting"].get<bool>()||status["stopping"].get<bool>()){
        message_="Web記録確認サーバーは起動済み、または起動・停止の処理中です。";return true;
    }
    if(!status["available"].get<bool>())throw std::runtime_error("web_receiver_native.exe が見つかりません。");
    SpawnSpec spec;spec.name="web-recordings";
    spec.program=(P(options_.app_root).parent_path()/"native_ui"/"bin"/"web_receiver_native.exe").wstring();
    spec.args={L"--root",P(options_.distribution_root).wstring(),L"--settings",P(options_.settings_path).wstring(),
               L"--data-dir",P(resolve_data_dir(audio_->data_dir(),options_.app_root)).wstring()};
    spec.working_dir=P(options_.distribution_root).wstring();
    std::string why;web_server_=Child::spawn(spec,&why);if(!web_server_)throw std::runtime_error(why);
    message_="Web記録確認サーバーを起動しています。http://127.0.0.1:9860/（RFアクセスキーで接続）";
    return true;
}

std::unique_ptr<Child> Controller::key_tool_process(const std::string& data_dir, const std::vector<std::wstring>& arguments) {
    if (options_.key_tool_hook) {
        std::string joined;
        for (const auto& a : arguments) joined += (joined.empty() ? "" : " ") + U(P(std::string(a.begin(), a.end())));
        options_.key_tool_hook("start " + joined, data_dir);
        return nullptr;
    }
    // Recording and frame analysis use the native tool. STD_T98_KEYTOOL_NATIVE=0 explicitly selects key_tool.py.
    const fs::path native_tool = P(options_.app_root).parent_path() / "native_ui" / "bin" / "recording_tool_native.exe";
    const char* native_switch = std::getenv("STD_T98_KEYTOOL_NATIVE");
    if (fs::exists(native_tool) && !(native_switch && std::string(native_switch) == "0")) {
        SpawnSpec native_spec;
        native_spec.name = "key-tool";
        native_spec.program = native_tool.wstring();
        native_spec.args = arguments;
        native_spec.environment = {{L"STD_T98_DATA_DIR", P(data_dir).wstring()}};
        native_spec.working_dir = P(options_.app_root).wstring();
        std::string native_why;
        auto native_child = Child::spawn(native_spec, &native_why);
        if (!native_child) throw std::runtime_error(native_why);
        return native_child;
    }
    const fs::path bundled = P(options_.app_root).parent_path() / "python";
    const fs::path program = fs::exists(bundled / "pythonw.exe") ? bundled / "pythonw.exe" : bundled / "python.exe";
    SpawnSpec spec;
    spec.name = "key-tool";
    spec.program = program.wstring();
    spec.args = {(P(options_.app_root) / "key_tool.py").wstring()};
    spec.args.insert(spec.args.end(), arguments.begin(), arguments.end());
    spec.environment = {{L"STD_T98_DATA_DIR", P(data_dir).wstring()}};
    spec.working_dir = P(options_.app_root).wstring();
    std::string why;
    auto child = Child::spawn(spec, &why);
    if (!child) throw std::runtime_error(why);
    return child;
}

bool Controller::key_tool_starting(const std::string& data_dir) {
    const auto it = key_tools_.find(data_dir);
    return it != key_tools_.end() && it->second.first && !it->second.first->poll() && steady() - it->second.second < kStartupSeconds;
}

bool Controller::start_background_key_tool() {
    if (options_.memory_preferences || options_.follower || std::getenv("STD_T98_NO_RESIDENT_TOOL")) return false;   // the follower still starts it while there is one
    const std::string data_dir = resolve_data_dir(audio_->data_dir(), options_.app_root);
    if (key_tool::running(data_dir) || key_tool_starting(data_dir)) return false;
    try {
        auto child = key_tool_process(data_dir, {L"--background", L"--parent-pid", std::to_wstring(GetCurrentProcessId())});
        key_tools_[data_dir] = {std::move(child), steady()};
    } catch (const std::exception&) {
        return false;
    }
    return true;
}

bool Controller::key_tool_request(const std::string& action, const nlohmann::json& request) {
    if (action != "key_tool" && action != "open_recording") return false;
    std::string data_directory;
    bool has_directory = false, frame_anatomy = false;
    std::optional<std::string> open_path;
    if (action == "key_tool") {
        const auto folder = request.find("data_directory");
        const auto anatomy = request.find("frame_anatomy");
        if ((folder != request.end() && !folder->is_null() && !folder->is_string()) || (anatomy != request.end() && !anatomy->is_boolean())) throw std::runtime_error("Invalid tool request");
        if (folder != request.end() && folder->is_string()) { data_directory = folder->get<std::string>(); has_directory = !data_directory.empty(); }
        frame_anatomy = anatomy != request.end() && anatomy->get<bool>();
    } else {
        const auto path = request.find("path");
        if (path == request.end() || !path->is_string() || path->get<std::string>().empty()) throw std::runtime_error("Invalid recording");
        open_path = path->get<std::string>();
    }
    const std::string data_dir = resolve_data_dir(has_directory ? data_directory : audio_->data_dir(), options_.app_root);
    if (frame_anatomy) {
        auto child = key_tool_process(data_dir, {L"--frame-anatomy"});
        if (child) anatomy_windows_.push_back(std::move(child));
        message_ = "フレーム解析を開きました。";
        return true;
    }
    const std::string shown_message = open_path ? "記録確認ツールで再生します: " + file_name(*open_path) : std::string("記録確認ツールを開きました。");
    const bool shown = options_.key_tool_hook ? (options_.key_tool_hook(open_path ? "open " + *open_path : "show", data_dir), false) : (open_path ? key_tool::send_open(data_dir, *open_path) : key_tool::send_show(data_dir));
    if (shown) { message_ = shown_message; return true; }   // the tool already running for this data folder shows it
    if (key_tool_starting(data_dir)) { message_ = "記録確認ツールを起動しています。少し待ってからもう一度押してください。"; return true; }
    std::vector<std::wstring> arguments = {L"--resident", L"--parent-pid", std::to_wstring(GetCurrentProcessId())};
    if (open_path) { arguments.push_back(L"--open"); arguments.push_back(P(*open_path).wstring()); }
    key_tools_[data_dir] = {key_tool_process(data_dir, arguments), steady()};
    message_ = shown_message;
    return true;
}

}  // namespace t98
