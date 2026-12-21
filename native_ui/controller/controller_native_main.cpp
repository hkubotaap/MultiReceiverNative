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
// controller_native.exe: the receiver controller as its own process (the C++ twin of app/tools/native_controller.py). The window starts it
// with --ready-file (written once the server listens: host, port, token, pid) and --parent-pid (the controller ends with the window).
// Folders: --app-root is the Python app folder (default: ..\app next to this program); the distribution root is its parent, holding
// config\settings.json, config\profiles and data\. --fake-stack replaces the receiver stack with one that only answers (tests).
#include <windows.h>

#include <atomic>
#include <csignal>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <thread>

#include "controller_server.hpp"
#include "follower_link.hpp"
#include "sdr_holders.hpp"
#include "u8fs.hpp"

using nlohmann::json;
using namespace t98;
namespace fs = std::filesystem;

namespace {

std::string utf8(const std::wstring& w) { return fs::path(w).u8string(); }

// A stack that is always running and does nothing: for tests of the window protocol
class NullStack : public StackPort {
public:
    explicit NullStack(std::vector<std::string> args) : args_(std::move(args)) {}
    bool start(std::string*) override { return true; }
    void poll(int) override {}
    void stop() override {}
    const std::string& exit_message() const override { return exit_; }
    std::vector<ProcessView> process_views() const override { return {}; }
    const Aggregator* aggregator() const override { return nullptr; }
    const std::vector<std::string>& backend_args() const override { return args_; }
    bool set_squelch(double) override { return true; }
    bool set_gain(bool, double, bool) override { return true; }
    bool set_hackrf_gain(bool, double, double, bool) override { return true; }
    bool set_call_channels(const std::vector<double>&, bool) override { return true; }
    bool set_band(double, long long, const std::vector<std::string>& args) override { args_ = args; return true; }

private:
    std::vector<std::string> args_;
    std::string exit_;
};


// An abort or an unhandled exception leaves the module offsets of its call stack in %TEMP%\t98-controller-crash.log (resolve them with bin\controller_native.map).
void write_crash_log(const char* what, unsigned long code) {
    void* frames[40];
    const USHORT n = CaptureStackBackTrace(0, 40, frames, nullptr);
    const auto base = reinterpret_cast<std::uintptr_t>(GetModuleHandleW(nullptr));
    wchar_t temp[MAX_PATH] = {0};
    GetTempPathW(MAX_PATH, temp);
    std::ofstream log(std::filesystem::path(temp) / "t98-controller-crash.log", std::ios::app);
    SYSTEMTIME now;
    GetLocalTime(&now);
    log << now.wYear << "-" << now.wMonth << "-" << now.wDay << " " << now.wHour << ":" << now.wMinute << ":" << now.wSecond << " " << what << " code=" << std::hex << code << " frames:";
    for (USHORT i = 0; i < n; ++i) log << " " << (reinterpret_cast<std::uintptr_t>(frames[i]) - base);
    log << std::dec << "\n";
}
LONG WINAPI crash_filter(EXCEPTION_POINTERS* info) { write_crash_log("exception", info->ExceptionRecord->ExceptionCode); return EXCEPTION_CONTINUE_SEARCH; }
void install_crash_log() {
    SetUnhandledExceptionFilter(crash_filter);
    std::set_terminate([] { write_crash_log("terminate", 0); std::abort(); });
    std::signal(SIGABRT, [](int) { write_crash_log("abort", 0); });
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    install_crash_log();
    std::string ready_file, app_root, service_python;
    DWORD parent_pid = 0;
    bool fake_stack = false, mock = false, follower = false, follower_forced = false;   // the Python follower is off: every feature is in this process (--follower brings it back, for comparing with the Python controller)
    for (int i = 1; i < argc; ++i) {
        const std::wstring arg = argv[i];
        auto value = [&]() { if (i + 1 >= argc) { std::cerr << "missing value for " << utf8(arg) << "\n"; std::exit(2); } return utf8(argv[++i]); };
        if (arg == L"--ready-file") ready_file = value();
        else if (arg == L"--app-root") app_root = value();
        else if (arg == L"--service-python") service_python = value();
        else if (arg == L"--parent-pid") parent_pid = static_cast<DWORD>(std::stoul(value()));
        else if (arg == L"--fake-stack") fake_stack = true;
        else if (arg == L"--mock") mock = true;
        else if (arg == L"--no-follower") follower = false;
        else if (arg == L"--follower") { follower = true; follower_forced = true; }
        else { std::cerr << "unknown argument " << utf8(arg) << "\n"; return 2; }
    }
    if (ready_file.empty()) { std::cerr << "--ready-file is required\n"; return 2; }
    if (mock) { std::cerr << "the native controller has no mock mode\n"; return 2; }
    if (app_root.empty()) {
        wchar_t path[MAX_PATH * 4];
        GetModuleFileNameW(nullptr, path, static_cast<DWORD>(sizeof path / sizeof path[0]));
        app_root = utf8((fs::path(path).parent_path().parent_path() / L"app").wstring());
    }
    const fs::path app = P(app_root);
    const fs::path distribution = app.parent_path();
    ControllerOptions options;
    options.app_root = U(app);
    options.distribution_root = U(distribution);
    options.profile_directory = U(distribution / "config" / "profiles");
    options.settings_path = U(distribution / "config" / "settings.json");
    options.audio_path = "";
    options.sleep_supported = !fake_stack;
    options.custom_bands = U(distribution / "data" / "custom_bands.json");
    char override_path[1024] = {};
    const DWORD override_size = GetEnvironmentVariableA("STD_T98_CUSTOM_BANDS", override_path, sizeof override_path);
    if (override_size > 0 && override_size < sizeof override_path) options.custom_bands = override_path;   // set but empty means no user bands: not detected, as the file is optional anyway
    if (!service_python.empty()) options.service_python = service_python;
    else if (fs::exists(distribution / "python" / "python.exe")) options.service_python = U(distribution / "python" / "python.exe");
    if (!fake_stack) options.has_holders = [] { return !find_holders(list_processes(), static_cast<std::int64_t>(GetCurrentProcessId())).empty(); };
    if (fake_stack) options.factory = [](const StackOptions& stack) -> std::unique_ptr<StackPort> { return std::make_unique<NullStack>(stack.backend_args); };

    // The Python follower serves the features that are not ported yet (a fake stack has none unless asked for)
    std::shared_ptr<FollowerLink> follower_link;
    if (follower && (!fake_stack || follower_forced) && !options.service_python.empty()) {
        FollowerOptions follower_options;
        follower_options.python = P(options.service_python).wstring();
        follower_options.app_root = app.wstring();
        follower_options.ready_file = ready_file + ".follower";
        follower_options.parent_pid = GetCurrentProcessId();
        const fs::path library = fs::path(options.service_python).parent_path() / "Library" / "bin";
        if (fs::is_directory(library)) follower_options.library_path = library.wstring();
        auto link = std::make_shared<FollowerLink>(follower_options);
        std::string error;
        if (link->start(&error)) {
            follower_link = link;
            options.follower = link;
        } else {
            std::cerr << "the Python follower did not start: " << error << "\n";
        }
    }
    try {
        Controller controller(options);
        ControllerServer server(controller);
        std::atomic<bool> parent_gone{false};
        std::thread watcher;
        struct WatcherGuard { std::thread& thread; std::atomic<bool>& gone; ~WatcherGuard() { gone = true; if (thread.joinable()) thread.join(); } } watcher_guard{watcher, parent_gone};   // an exception below must not meet a joinable thread
        if (parent_pid) {
            HANDLE parent = OpenProcess(SYNCHRONIZE, FALSE, parent_pid);   // a handle, not the pid: the pid may be reused after the parent exits
            if (!parent) { std::cerr << "the launcher no longer exists\n"; return 1; }
            watcher = std::thread([&, parent] {
                while (!controller.closed() && !parent_gone) {
                    if (WaitForSingleObject(parent, 200) != WAIT_TIMEOUT) { parent_gone = true; server.stop(); break; }
                }
                CloseHandle(parent);
            });
        }
        const json ready = {{"host", "127.0.0.1"}, {"port", server.port()}, {"token", controller.token()}, {"pid", static_cast<int>(GetCurrentProcessId())}};
        const fs::path final_path = P(ready_file);
        fs::path staging = final_path;
        staging.replace_extension(".part");
        {
            std::ofstream out(staging, std::ios::binary | std::ios::trunc);
            out << ready.dump();
        }
        fs::rename(staging, final_path);
        server.run();
        parent_gone = true;
        if (watcher.joinable()) watcher.join();
    } catch (const std::exception& e) {
        std::cerr << e.what() << "\n";
        return 1;
    }
    return 0;
}
